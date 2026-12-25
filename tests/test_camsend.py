"""End-to-end tests: the real sender and worker, with ssh, ForgeFF and ffprobe faked.

The "mini" is a temporary directory on this machine; rsync, perl and bash are real.
CAMSEND_PLUGIN points the suite at another copy of the plugin (mutation checks).
"""
import importlib.machinery
import importlib.util
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

PLUGIN = Path(os.environ.get("CAMSEND_PLUGIN") or Path(__file__).resolve().parent.parent)
CAMSEND = PLUGIN / "camsend"
WORKER = PLUGIN / "mini/camsend-worker"

# setsid: a real sshd runs the command outside the sender's process group.
FAKE_SSH = r'''#!/bin/bash
echo "$*" >> "$FAKE_SSH_LOG"
[[ $* == *" -O "* || -f $FAKE_CONNECTED ]] || exit 255
if [[ -n ${FAKE_SSH_FAIL:-} && $* == *"$FAKE_SSH_FAIL"* && -s $FAKE_SSH_FAILURES ]]; then
  sed -i 1d "$FAKE_SSH_FAILURES"; exit 255
fi
while [[ ${1:-} == -* ]]; do
  case $1 in
    --) shift; break ;;
    -O) [[ -f $FAKE_CONNECTED ]]; exit ;;
    -o|-e|-p|-l|-i) shift 2 ;;
    *) shift ;;
  esac
done
shift
cd "$FAKE_MINI_HOME" && HOME=$FAKE_MINI_HOME exec setsid -w bash -c "$*"
'''

# Stands in for `forgeff convert INPUT --preset ... --output OUT`.
FAKE_FORGEFF = r'''#!/bin/bash
input=$2; out=''
# shellcheck disable=SC2153  # FAKE_LOG comes from the test environment
echo "$*" >> "$FAKE_LOG"
while (( $# )); do [[ $1 == --output ]] && out=$2; shift; done
name=$(basename "$input")
[[ $name == "${FAKE_FAIL:-}" ]] && exit 1
if [[ -n ${FAKE_SLOW:-} ]]; then
  [[ -n ${FAKE_STUBBORN:-} ]] && trap '' TERM
  echo $$ > "$FAKE_SLOW"; sleep 60 & echo $! >> "$FAKE_SLOW"; wait
fi
[[ -n ${FAKE_DELAY:-} ]] && sleep "$FAKE_DELAY"
if [[ $name == "${FAKE_SHORT:-}" ]]; then echo '0000ftyp duration=1.0' > "$out"
elif [[ $name == *.webm ]]; then echo '0000ftyp duration=13.4' > "$out"
elif [[ $name == "${FAKE_NA:-}" ]]; then echo '0000ftyp duration=N/A' > "$out"
else cp "$input" "$out"; fi
echo out_time_us=6700000
echo speed=2.5x
[[ -n ${FAKE_HOLD:-} ]] && sleep "$FAKE_HOLD"
exit 0
'''

# Refuses to probe unless the demuxer and protocols are pinned.
FAKE_FFPROBE = r'''#!/bin/bash
file=${!#}
container=mov
case $(head -c 12 "$file" | od -An -tx1 | tr -d ' \n') in
  1a45dfa3*) container=matroska ;;
  52494646????????41564920) container=avi ;;
  47*|????????47*) container=mpegts ;;
esac
[[ "$*" == *"-f $container -protocol_whitelist file"* ]] || exit 9
if [[ "$*" == *codec_name* ]]; then echo hevc; else LC_ALL=C sed -n '1s/.*duration=//p' "$file"; fi
'''


def load_module():
    loader = importlib.machinery.SourceFileLoader("camsend_module", str(CAMSEND))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


def _alive(pid):
    try:
        state = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0]
    except (FileNotFoundError, ProcessLookupError):
        return False
    return state != "Z"


def processes_mentioning(text):
    found = []
    for entry in Path("/proc").iterdir():
        if entry.name.isdigit() and int(entry.name) != os.getpid():
            try:
                if text.encode() in (entry / "cmdline").read_bytes() and _alive(int(entry.name)):
                    found.append(int(entry.name))
            except OSError:
                pass
    return found


class CamSendTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="camsend-test-"))
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.addCleanup(self.stop_everything)      # runs before the rmtree
        self.card = self.tmp / "card"
        self.mini = self.tmp / "mini"
        self.dest = self.mini / "Out Videos"
        self.jobs = self.dest / ".camsend"
        self.state = self.tmp / "state"
        self.home = self.tmp / "Back Home"
        self.cache = self.tmp / "cache"
        self.bin = self.tmp / "bin"
        for directory in (self.card, self.mini, self.bin):
            directory.mkdir()
        for name, body in (("ssh", FAKE_SSH), ("forgeff", FAKE_FORGEFF), ("ffprobe", FAKE_FFPROBE)):
            self.script(name, body)
        self.connected = self.tmp / "connected"
        self.connected.touch()
        self.log = self.tmp / "forgeff.log"
        self.ssh_log = self.tmp / "ssh.log"
        self.pid_files = []
        self.env = dict(
            os.environ,
            PATH=f"{self.bin}:{os.environ['PATH']}",
            CAMSEND_SSH=str(self.bin / "ssh"),
            CAMSEND_STATE_DIR=str(self.state),
            CAMSEND_CACHE_DIR=str(self.cache),
            CAMSEND_TERMINAL="true",
            CAMSEND_NOTIFY="true",
            CAMSEND_INHIBIT="",
            CAMSEND_CONNECT_TIMEOUT="1",
            CAMSEND_POLL="0.1",
            CAMSEND_TICK="0.1",
            CAMSEND_IDLE="20",
            CAMSEND_KILL_WAIT="1",
            CAMSEND_STOP_WAIT="10",
            CAMSEND_ROOM="0",
            CAMSEND_CONFIG=str(self.tmp / "shell.json"),
            CAMSEND_DRIVES=str(self.tmp / "drives"),
            FAKE_CONNECTED=str(self.connected),
            FAKE_MINI_HOME=str(self.mini),
            FAKE_LOG=str(self.log),
            FAKE_SSH_LOG=str(self.ssh_log),
            FAKE_SSH_FAILURES=str(self.tmp / "failures"),
        )
        self.options = ["--host", "mini", "--dest", str(self.dest),
                        "--forgeff", str(self.bin / "forgeff"), "--source", str(self.card),
                        "--fetch-to", str(self.home)]

    # helpers

    def script(self, name, body):
        path = self.bin / name
        path.write_text(body)
        path.chmod(0o755)
        return path

    def stop_everything(self):
        for pid_file in self.pid_files:
            if pid_file.exists():
                for pid in pid_file.read_text().split():
                    self.kill(int(pid))
        for _ in range(50):
            left = processes_mentioning(str(self.tmp))
            if not left:
                return
            for pid in left:
                self.kill(pid)
            time.sleep(0.1)
        self.fail(f"processes left running: {left}")

    @staticmethod
    def kill(pid):
        try:
            os.kill(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass

    def clip(self, name, duration="13.4", payload="x" * 2000, mtime=1_700_000_000, card=None):
        path = (card or self.card) / name
        path.write_text(f"0000ftyp duration={duration}\n{payload}")
        os.utime(path, (mtime, mtime))
        return path

    def camsend(self, *command, **env):
        return subprocess.run([sys.executable, str(CAMSEND), *self.options, *command],
                              env=dict(self.env, **env), capture_output=True, text=True, timeout=60)

    def job(self):
        return json.loads((self.state / "job.json").read_text())

    def run_job(self, **env):
        self.camsend("run", **env)
        return self.job()

    def worker(self, *args, **env):
        return subprocess.run(["bash", str(WORKER), args[0], str(self.dest), *args[1:]],
                              env=dict(self.env, **env), capture_output=True, text=True,
                              timeout=60, cwd=self.mini)

    def start_worker(self, **env):
        process = subprocess.Popen(
            ["bash", str(WORKER), "run", str(self.dest), str(self.bin / "forgeff"), "60", "hevc-8bit"],
            env=dict(self.env, **env), cwd=self.mini, start_new_session=True,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(process.wait, 10)
        self.addCleanup(self.kill, process.pid)
        return process

    def queue(self, path, clip_id="1-1-000000000abc"):
        folder = self.jobs / "inbox" / clip_id
        folder.mkdir(parents=True)
        shutil.copy2(path, folder / path.name)
        return folder / path.name

    def slow_env(self, **extra):
        pid_file = self.tmp / f"pids{len(self.pid_files)}"
        self.pid_files.append(pid_file)
        return dict(FAKE_SLOW=str(pid_file), **extra), pid_file

    def wait_for(self, condition, what, seconds=20):
        deadline = time.time() + seconds
        while not condition():
            self.assertLess(time.time(), deadline, what)
            time.sleep(0.05)

    def wait_encoder(self, pid_file):
        self.wait_for(lambda: pid_file.exists() and len(pid_file.read_text().split()) == 2,
                      "encoder never started")
        return [int(p) for p in pid_file.read_text().split()]

    def outputs(self):
        """Converted videos wherever they are: the mini hands them over and deletes its own."""
        return sorted({p.name for folder in (self.dest, self.home) for p in folder.glob("*.mp4")})

    def result(self, name):
        return next(f / name for f in (self.home, self.dest) if (f / name).exists())

    def encoded(self):
        return len(self.log.read_text().splitlines()) if self.log.exists() else 0

    # the basics

    def test_converts_every_clip_and_leaves_the_card_alone(self):
        originals = {n: self.clip(n).read_bytes() for n in ("A_1.MP4", "A_2.MP4")}
        job = self.run_job()
        self.assertEqual(job["phase"], "done", job)
        self.assertEqual((job["total"], job["converted"], job["failed"]), (2, 2, []))
        self.assertEqual(self.outputs(), ["A_1.mp4", "A_2.mp4"])
        self.assertEqual({p.name: p.read_bytes() for p in self.card.iterdir()}, originals)
        self.assertEqual([p for p in (self.jobs / "inbox").rglob("*") if p.is_file()], [])
        self.assertIn("--preset hevc-8bit --quality 60", self.log.read_text())

    def test_second_run_converts_only_new_clips(self):
        self.clip("A_1.MP4")
        self.run_job()
        self.clip("A_2.MP4")
        job = self.run_job()
        self.assertEqual((job["total"], job["converted"]), (1, 1))
        self.assertEqual(self.encoded(), 2)

    def test_failed_clip_is_reported_and_retried_next_time(self):
        self.clip("A_1.MP4")
        self.clip("A_2.MP4")
        job = self.run_job(FAKE_FAIL="A_1.MP4")
        self.assertEqual((job["phase"], job["converted"], job["failed"]), ("done", 1, ["A_1.MP4"]))
        job = self.run_job()
        self.assertEqual((job["total"], job["converted"], job["failed"]), (1, 1, []))
        self.assertEqual(self.outputs(), ["A_1.mp4", "A_2.mp4"])

    def test_truncated_output_counts_as_failed(self):
        self.clip("A_1.MP4")
        self.assertEqual(self.run_job(FAKE_SHORT="A_1.MP4")["failed"], ["A_1.MP4"])
        self.assertEqual(self.outputs(), [])

    def test_interrupted_copy_is_resumed(self):
        clip = self.clip("A_1.MP4")
        folder = self.jobs / "inbox" / load_module().clip_id(clip)
        folder.mkdir(parents=True)
        (folder / "A_1.MP4.part").write_bytes(clip.read_bytes()[:700])
        self.assertEqual(self.run_job()["converted"], 1)
        self.assertEqual(self.result("A_1.mp4").read_bytes(), clip.read_bytes())

    def test_unsafe_file_name_is_skipped_not_executed(self):
        self.clip("A_1.MP4")
        self.clip("x$(touch pwned).MP4")
        job = self.run_job()
        self.assertEqual((job["total"], job["skipped"]), (1, 1))
        self.assertEqual(list(self.tmp.rglob("pwned")), [])

    def test_missing_card(self):
        shutil.rmtree(self.card)
        self.assertEqual(self.run_job()["error"], "no-card")

    def test_unplugged_destination_drive(self):
        self.clip("A_1.MP4")
        self.options[3] = "/Volumes/NoSuchDrive/CamSend"
        self.assertEqual(self.run_job()["error"], "drive")

    def test_connection_that_never_opens(self):
        self.clip("A_1.MP4")
        self.connected.unlink()
        self.assertEqual(self.run_job()["error"], "connect")

    def test_cancel_stops_the_encoder(self):
        self.clip("A_1.MP4")
        env, pid_file = self.slow_env()
        self.camsend("start", **env)
        pids = self.wait_encoder(pid_file)
        self.camsend("cancel")
        self.wait_for(lambda: not any(map(_alive, pids)), "encoder survived cancel", 5)
        self.assertEqual(self.job()["phase"], "cancelled")
        self.assertEqual(self.outputs(), [])

    def test_status_counts_new_clips(self):
        self.clip("A_1.MP4")
        status = json.loads(self.camsend("status").stdout)
        self.assertEqual((status["card"]["clips"], status["new"], status["job"]), (1, 1, None))
        self.run_job()
        self.clip("A_2.MP4")
        status = json.loads(self.camsend("status").stdout)
        self.assertEqual((status["card"]["clips"], status["new"]), (2, 1))

    def test_job_whose_process_died_reads_as_interrupted(self):
        self.state.mkdir(mode=0o700)
        (self.state / "job.json").write_text(json.dumps({"phase": "copying"}))
        job = json.loads(self.camsend("status").stdout)["job"]
        self.assertEqual((job["phase"], job["error"]), ("error", "interrupted"))

    # the copy on the mini may be the last one: the card can be formatted by then

    def kept(self):
        return sorted(p.name.split("-", 3)[3] for p in (self.jobs / "failed").iterdir())

    def test_failed_copy_survives_the_next_run(self):
        clip = self.clip("A_1.MP4")
        self.run_job(FAKE_FAIL="A_1.MP4")
        clip.unlink()                      # the card was formatted
        self.clip("A_2.MP4")
        job = self.run_job()
        self.assertEqual(self.kept(), ["A_1.MP4"])
        self.assertEqual((job["converted"], job["kept"]), (1, 1), job)

    def test_successful_retry_drops_the_kept_copy(self):
        self.clip("A_1.MP4")
        self.run_job(FAKE_FAIL="A_1.MP4")
        job = self.run_job()
        self.assertEqual((job["converted"], job["kept"]), (1, 0), job)
        self.assertEqual(self.kept(), [])

    def test_kept_copy_is_gone_before_the_clip_reads_as_done(self):
        self.worker("prepare")
        queued = self.queue(self.clip("A_1.MP4"))
        kept = self.jobs / "failed" / f"{queued.parent.name}-A_1.MP4"
        shutil.copy2(queued, kept)
        ledger = self.jobs / "ledger.tsv"
        os.mkfifo(ledger)                  # holds the worker at the moment of recording
        self.worker("eof")
        process = self.start_worker()
        self.wait_for(lambda: self.outputs() == ["A_1.mp4"], "clip was never converted")
        time.sleep(0.3)
        left = kept.exists()
        ledger.read_text()                 # let the worker record and finish
        process.wait(10)
        self.assertFalse(left, "a clip could read as done while its failed copy remains")

    def test_clip_left_in_the_queue_is_part_of_the_next_job(self):
        self.worker("prepare")
        gone = self.clip("A_1.MP4")
        self.queue(gone)
        gone.unlink()                      # no longer on the card
        job = self.run_job(FAKE_FAIL="A_1.MP4", FAKE_DELAY="0.5")
        self.assertEqual((job["phase"], job["total"], job["failed"]), ("done", 1, ["A_1.MP4"]), job)

    # audit 1: a queued clip with the same name must never be overwritten

    def test_01_same_name_queued_clip_is_not_overwritten(self):
        self.clip("C0001.MP4", payload="first")
        first = subprocess.Popen([sys.executable, str(CAMSEND), *self.options, "run"],
                                 env=dict(self.env, FAKE_DELAY="3"), start_new_session=True,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.wait_for(lambda: self.encoded() == 1, "first clip never started encoding")
        os.killpg(first.pid, signal.SIGKILL)      # the laptop goes away mid-encode
        first.wait()
        self.clip("C0001.MP4", payload="another clip entirely", mtime=1_700_000_500)
        job = self.run_job()
        self.assertEqual((job["phase"], job["failed"]), ("done", []), job)
        texts = sorted(self.result(name).read_text().split("\n", 1)[1] for name in self.outputs())
        self.assertEqual(texts, ["another clip entirely", "first"])

    # audit 2: equal name and size is not the same clip

    def test_02_same_name_and_size_is_still_a_new_clip(self):
        self.clip("C0001.MP4", payload="aaaa")
        self.run_job()
        self.clip("C0001.MP4", payload="bbbb", mtime=1_700_000_500)
        self.assertEqual(json.loads(self.camsend("status").stdout)["new"], 1)
        self.assertEqual(self.run_job()["converted"], 1)
        self.assertEqual(self.outputs(), ["C0001.mp4", "C0001_2.mp4"])
        self.assertIn("aaaa", self.result("C0001.mp4").read_text())

    def test_02_content_alone_tells_clips_apart(self):
        self.clip("C0001.MP4", payload="aaaa")
        self.run_job()
        self.clip("C0001.MP4", payload="bbbb")
        (self.cache / "ids.json").unlink(missing_ok=True)
        self.assertEqual(self.run_job()["total"], 1)

    def test_02_records_from_the_old_format_are_ignored_not_fatal(self):
        clip = self.clip("C0001.MP4")
        self.jobs.mkdir(parents=True)
        (self.jobs / "ledger.tsv").write_text(f"C0001.MP4\t{clip.stat().st_size}\tC0001.mp4\n")
        self.cache.mkdir()
        (self.cache / "done.json").write_text(json.dumps([["C0001.MP4", clip.stat().st_size]]))
        self.assertEqual(json.loads(self.camsend("status").stdout)["new"], 1)
        self.assertEqual(self.run_job()["converted"], 1)

    # audit 3: durations that are not numbers

    def test_03_unreadable_source_duration_fails_without_crashing(self):
        self.clip("A_1.MP4", duration="N/A")
        job = self.run_job(FAKE_DELAY="0.5")
        self.assertEqual((job["phase"], job["failed"]), ("done", ["A_1.MP4"]), job)
        self.assertEqual(self.outputs(), [])
        self.assertEqual(len(list((self.jobs / "failed").iterdir())), 1)

    def test_03_unreadable_output_duration_fails(self):
        self.clip("A_1.MP4")
        self.assertEqual(self.run_job(FAKE_NA="A_1.MP4")["failed"], ["A_1.MP4"])
        self.assertEqual(self.outputs(), [])

    def test_03_clip_that_cannot_be_moved_aside_is_not_encoded_forever(self):
        self.worker("prepare")
        self.queue(self.clip("A_1.MP4"))
        (self.jobs / "failed").chmod(0o500)
        self.addCleanup((self.jobs / "failed").chmod, 0o700)
        self.worker("eof")
        process = self.start_worker(FAKE_FAIL="A_1.MP4")
        self.assertEqual(process.wait(10), 0)
        self.assertEqual(self.encoded(), 1)

    # audit 4: start must not start itself

    def test_04_start_with_options_after_the_command_runs_once(self):
        self.clip("A_1.MP4")
        count = self.tmp / "starts"
        guard = self.script("guard", f'#!/bin/bash\necho x >> "{count}"\n'
                                     f'[[ $(wc -l < "{count}") -gt 3 ]] && exit 0\nexec "$@"\n')
        subprocess.run([sys.executable, str(CAMSEND), "start", *self.options],
                       env=dict(self.env, CAMSEND_INHIBIT=str(guard)), timeout=30, check=True)
        self.wait_for(lambda: (self.state / "job.json").exists() and self.job()["phase"] == "done",
                      "job never finished")
        time.sleep(0.5)
        self.assertEqual(count.read_text().split(), ["x"])

    # audit 5: replacing the worker must not rewrite a script that is running

    def test_05_worker_is_replaced_atomically(self):
        installed = self.mini / ".local/share/camsend/camsend-worker"
        installed.parent.mkdir(parents=True)
        installed.write_text("OLD")
        with installed.open() as old:
            self.clip("A_1.MP4")
            self.run_job()
            self.assertEqual(old.read(), "OLD")
        self.assertEqual(installed.read_text(), WORKER.read_text())
        self.assertEqual(sorted(p.name for p in installed.parent.iterdir()), ["camsend-worker"])
        self.assertTrue(WORKER.read_text().rstrip().endswith("exit 0"))

    # audit 6: flags are cleared only once the previous worker has seen them

    def test_06_prepare_waits_for_a_cancelled_worker(self):
        self.worker("prepare")
        self.queue(self.clip("A_1.MP4"))
        env, pid_file = self.slow_env(FAKE_STUBBORN="1", CAMSEND_TICK="1")
        process = self.start_worker(**env)
        pids = self.wait_encoder(pid_file)
        self.worker("stop")
        self.assertEqual(self.worker("prepare").returncode, 0)
        self.assertFalse(any(map(_alive, pids)), "old encoder still running")
        self.assertIsNotNone(process.poll(), "old worker still running")

    def test_06_prepare_lets_a_finishing_worker_finish(self):
        self.worker("prepare")
        process = self.start_worker(CAMSEND_TICK="1")
        self.wait_for(lambda: (self.jobs / "worker.pid").exists(), "worker never started")
        self.worker("eof")
        self.assertEqual(self.worker("prepare").returncode, 0)
        self.assertIsNotNone(process.poll(), "worker missed the eof flag")

    # audit 7: only a real worker counts as alive, and only one may run

    def test_07_stale_pid_of_another_process_is_ignored(self):
        self.jobs.mkdir(parents=True)
        (self.jobs / "lock").touch()
        (self.jobs / "worker.pid").write_text(f"{os.getpid()}\n")
        self.clip("A_1.MP4")
        self.assertEqual(self.run_job()["converted"], 1)

    def test_07_two_workers_started_together_encode_once(self):
        self.worker("prepare")
        self.queue(self.clip("A_1.MP4"))
        self.worker("eof")
        workers = [self.start_worker(FAKE_DELAY="1") for _ in range(4)]
        for process in workers:
            process.wait(20)
        self.assertEqual(self.encoded(), 1)
        self.assertEqual(self.outputs(), ["A_1.mp4"])

    # audit 8: a killed worker takes its encoder with it

    def test_08_terminating_the_worker_kills_the_encoder(self):
        self.worker("prepare")
        self.queue(self.clip("A_1.MP4"))
        env, pid_file = self.slow_env()
        process = self.start_worker(**env)
        pids = self.wait_encoder(pid_file)
        process.terminate()
        process.wait(10)
        self.wait_for(lambda: not any(map(_alive, pids)), "encoder outlived the worker", 5)

    def test_08_encoder_that_ignores_term_is_killed(self):
        self.worker("prepare")
        self.queue(self.clip("A_1.MP4"))
        env, pid_file = self.slow_env(FAKE_STUBBORN="1")
        process = self.start_worker(**env)
        pids = self.wait_encoder(pid_file)
        process.terminate()
        process.wait(10)
        self.wait_for(lambda: not any(map(_alive, pids)), "stubborn encoder survived", 5)

    # audit 9: state lives only in a private directory

    def test_09_refuses_to_run_without_a_runtime_directory(self):
        env = {k: v for k, v in self.env.items()
               if k not in ("XDG_RUNTIME_DIR", "CAMSEND_STATE_DIR")}
        result = subprocess.run([sys.executable, str(CAMSEND), *self.options, "status"],
                                env=env, capture_output=True, text=True, timeout=30)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("XDG_RUNTIME_DIR", result.stderr)

    def test_09_refuses_a_state_directory_others_can_write(self):
        self.state.mkdir()
        self.state.chmod(0o777)
        self.clip("A_1.MP4")
        result = self.camsend("run")
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse((self.state / "job.json").exists())

    # audit 10: the container decides nothing

    def test_10_playlist_disguised_as_a_clip_never_reaches_the_encoder(self):
        self.clip("A_1.MP4")
        (self.card / "B_1.MP4").write_text("ffconcat version 1.0 duration=13.4\nfile 'A_1.MP4'\n")
        job = self.run_job()
        self.assertEqual(job["failed"], ["B_1.MP4"], job)
        self.assertEqual(self.encoded(), 1)
        self.assertNotIn("B_1", self.log.read_text())

    @unittest.skipUnless(shutil.which("ffprobe"), "needs ffprobe")
    def test_10_real_ffprobe_rejects_a_playlist_with_these_flags(self):
        playlist = self.tmp / "list.mp4"
        playlist.write_text("ffconcat version 1.0\nfile 'other.mp4'\n")
        flags = [w for w in ("-f", "mov", "-protocol_whitelist", "file")]
        self.assertIn(" ".join(flags), WORKER.read_text())
        result = subprocess.run([shutil.which("ffprobe"), "-v", "error", *flags, str(playlist)],
                                capture_output=True)
        self.assertNotEqual(result.returncode, 0)

    # audit 11 and 14: what ssh is asked to do

    def test_11_connection_forwards_nothing_and_expires(self):
        self.connected.unlink()
        self.clip("A_1.MP4")
        asked = self.tmp / "terminal.log"
        terminal = self.script("terminal", f'#!/bin/bash\necho "$*" > "{asked}"\n')
        self.camsend("connect", CAMSEND_TERMINAL=str(terminal))
        command = asked.read_text()
        for wanted in ("ForwardAgent=no", "ClearAllForwardings=yes", "ControlPersist=10m", " -- mini"):
            self.assertIn(wanted, command)

    def test_24_a_socket_left_by_a_killed_ssh_does_not_block_reconnecting(self):
        # ControlMaster=yes refuses to replace a dead socket; auto does.
        self.connected.unlink()
        asked = self.tmp / "terminal.log"
        terminal = self.script("terminal", f'#!/bin/bash\necho "$*" > "{asked}"\n')
        self.camsend("connect", CAMSEND_TERMINAL=str(terminal))
        self.assertIn("ControlMaster=auto", asked.read_text())

    def test_24_only_connect_may_ask_for_the_key(self):
        self.clip("A_1.MP4")
        self.run_job()
        calls = [line for line in self.ssh_log.read_text().splitlines() if " mini" in line]
        self.assertTrue(calls)
        self.assertEqual([c for c in calls if "ProxyCommand=false" not in c], [])

    def test_14_host_that_looks_like_an_option_is_rejected(self):
        self.clip("A_1.MP4")
        self.options[1] = "-oProxyCommand=true"
        self.options[0:2] = ["--host=-oProxyCommand=true"]
        result = self.camsend("run")
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(self.ssh_log.exists())

    # audit 12, 13, 15, 16

    def test_12_cancel_signals_only_the_process_holding_the_lock(self):
        bystander = subprocess.Popen(["sleep", "30"], start_new_session=True)
        self.addCleanup(bystander.wait)
        self.addCleanup(bystander.kill)
        self.state.mkdir(mode=0o700)
        (self.state / "job.json").write_text(json.dumps({"phase": "copying", "pid": bystander.pid}))
        (self.state / "run.lock").write_text(str(bystander.pid))
        self.camsend("cancel")
        time.sleep(0.3)
        self.assertIsNone(bystander.poll())

    def test_13_broken_link_on_the_card_is_skipped(self):
        self.clip("A_1.MP4")
        (self.card / "B_1.MP4").symlink_to(self.tmp / "nowhere")
        job = self.run_job()
        self.assertEqual((job["phase"], job["converted"], job["skipped"]), ("done", 1, 1), job)

    def test_13_unexpected_error_is_logged_and_shown(self):
        self.clip("A_1.MP4").chmod(0)
        job = self.run_job()
        self.assertEqual((job["phase"], job["error"]), ("error", "internal"), job)
        self.assertIn("PermissionError", (self.cache / "camsend.log").read_text())

    def test_15_shooting_time_survives(self):
        self.clip("A_1.MP4", mtime=1_600_000_000)
        self.run_job()
        self.assertEqual(int(self.result("A_1.mp4").stat().st_mtime), 1_600_000_000)

    def test_16_every_text_in_the_widget_is_plain(self):
        source = (PLUGIN / "BarWidget.qml").read_text()
        blocks = source.split("Text {")[1:]
        self.assertTrue(blocks)
        for block in blocks:
            self.assertIn("textFormat: Text.PlainText", block.split("}")[0])

    # second audit: a hiccup in the link, a killed worker, a damaged cache

    def fail_ssh(self, matching, times):
        (self.tmp / "failures").write_text("x\n" * times)
        return {"FAKE_SSH_FAIL": matching}

    def test_20_one_failed_poll_does_not_end_the_job(self):
        self.clip("A_1.MP4")
        process = self.start_run(FAKE_DELAY="1.5")
        self.wait_for(lambda: self.phase() == "converting", "never got to converting")
        self.connected.unlink()
        time.sleep(0.3)
        self.connected.touch()
        process.wait(20)
        job = self.job()
        self.assertEqual((job["phase"], job["converted"]), ("done", 1), job)

    def test_20_failing_polls_on_an_open_connection_are_retried(self):
        self.clip("A_1.MP4")
        job = self.run_job(FAKE_DELAY="0.5", **self.fail_ssh("camsend-worker status", 2))
        self.assertEqual((job["phase"], job["converted"]), ("done", 1), job)

    def test_20_a_permanent_failure_still_ends_the_job(self):
        self.clip("A_1.MP4")
        job = self.run_job(**self.fail_ssh("camsend-worker status", 9999))
        self.assertEqual((job["phase"], job["error"]), ("error", "connect"), job)

    def start_run(self, *files, **env):
        process = subprocess.Popen([sys.executable, str(CAMSEND), *self.options, "run", *files],
                                   env=dict(self.env, **env), start_new_session=True,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(process.wait, 10)
        self.addCleanup(self.kill, process.pid)
        return process

    def phase(self):
        return self.job()["phase"] if (self.state / "job.json").exists() else None

    def test_21_lost_connection_is_shown_and_waited_out(self):
        self.clip("A_1.MP4")
        process = self.start_run(FAKE_DELAY="1")
        self.wait_for(lambda: self.phase() == "converting", "never got to converting")
        self.connected.unlink()
        self.wait_for(lambda: self.job()["waiting"], "the job never said it is waiting")
        self.wait_for(lambda: self.outputs() == ["A_1.mp4"], "the mini stopped too")
        time.sleep(1.5)                    # far more than the retries of an open connection
        self.assertIsNone(process.poll(), "gave up while disconnected")
        self.connected.touch()             # the key was touched again
        process.wait(20)
        job = self.job()
        self.assertEqual((job["phase"], job["waiting"], job["fetched"]), ("done", False, 1), job)

    def test_21_connection_lost_while_copying_resumes(self):
        self.clip("A_1.MP4")
        self.clip("A_2.MP4")
        real = shutil.which("rsync")
        flag = self.tmp / "dropped"
        self.script("rsync", f'#!/bin/bash\nif [[ ! -e "{flag}" ]]; then touch "{flag}"; '
                             f'rm "{self.connected}"; exit 12; fi\nexec {real} "$@"\n')
        process = self.start_run()
        self.wait_for(lambda: flag.exists() and self.job()["waiting"], "not waiting")
        self.connected.touch()
        process.wait(20)
        self.assertEqual((self.job()["phase"], self.job()["converted"]), ("done", 2), self.job())

    def test_21_waiting_ends_eventually(self):
        self.clip("A_1.MP4")
        process = self.start_run(FAKE_DELAY="1", CAMSEND_RECONNECT="0.5")
        self.wait_for(lambda: self.phase() == "converting", "never got to converting")
        self.connected.unlink()
        process.wait(20)
        self.assertEqual(self.job()["error"], "connect")

    def output_paths(self):
        return [line.split("--output ")[1].split(" --overwrite")[0]
                for line in self.log.read_text().splitlines()]

    def test_22_killed_worker_leaves_nothing_the_next_one_can_trip_over(self):
        self.worker("prepare")
        self.queue(self.clip("A_1.MP4"))
        env, pid_file = self.slow_env()
        first = self.start_worker(**env)
        encoder = self.wait_encoder(pid_file)[0]
        first.kill()                       # SIGKILL: no trap runs
        first.wait()
        stale = Path(self.output_paths()[0])
        stale.write_text("half a video")
        self.worker("eof")
        self.assertEqual(self.start_worker().wait(20), 0)
        old, new = self.output_paths()
        self.assertNotEqual(old, new)
        self.assertFalse(_alive(encoder), "the orphaned encoder still runs")
        self.assertFalse(stale.exists(), "half-written file left behind")
        self.assertEqual(self.outputs(), ["A_1.mp4"])

    def test_23_damaged_id_cache_counts_as_empty(self):
        clip = self.clip("A_1.MP4")
        self.cache.mkdir()
        stamp = [clip.stat().st_size, clip.stat().st_mtime_ns]
        for damaged in ([], 5, {str(clip): 7}, {str(clip): [stamp]}, {str(clip): [stamp, 5]},
                        {str(clip): [stamp, "../../x"]}):
            with self.subTest(damaged=damaged):
                (self.cache / "ids.json").write_text(json.dumps(damaged))
                result = self.camsend("status")
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(json.loads(result.stdout)["new"], 1)
        self.assertEqual(self.run_job()["converted"], 1)

    def test_23_other_damaged_files_do_not_crash_status(self):
        self.clip("A_1.MP4")
        self.cache.mkdir()
        self.state.mkdir(mode=0o700)
        for name in ("done.json", "fetched.json", "wanted.json"):
            (self.cache / name).write_text("7")
        (self.state / "job.json").write_text("[1]")
        result = self.camsend("status")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIsNone(json.loads(result.stdout)["job"])

    # converted videos come back to the laptop

    def local(self):
        return sorted(p.name for p in self.home.iterdir()) if self.home.exists() else []

    def test_30_videos_come_back(self):
        self.clip("A_1.MP4", mtime=1_600_000_000)
        self.clip("A_2.MP4")
        job = self.run_job()
        self.assertEqual((job["phase"], job["fetched"]), ("done", 2), job)
        self.assertEqual(self.local(), ["A_1.mp4", "A_2.mp4"])
        self.assertEqual((self.home / "A_1.mp4").read_bytes(), (self.card / "A_1.MP4").read_bytes())
        self.assertEqual(int((self.home / "A_1.mp4").stat().st_mtime), 1_600_000_000)

    def test_30_an_existing_local_file_is_never_overwritten(self):
        self.home.mkdir()
        (self.home / "A_1.mp4").write_text("mine")
        self.clip("A_1.MP4")
        self.run_job()
        self.assertEqual((self.home / "A_1.mp4").read_text(), "mine")
        self.assertEqual(self.local(), ["A_1.mp4", "A_1_2.mp4"])

    def test_30_card_clips_are_fetched_once(self):
        self.clip("A_1.MP4")
        self.run_job()
        (self.home / "A_1.mp4").unlink()   # sent and deleted
        self.clip("A_2.MP4")
        self.run_job()
        self.assertEqual(self.local(), ["A_2.mp4"])

    def test_30_empty_folder_setting_leaves_videos_on_the_mini(self):
        self.options += ["--fetch-to="]
        self.clip("A_1.MP4")
        self.assertEqual(self.run_job()["phase"], "done")
        self.assertEqual((self.outputs(), self.local()), (["A_1.mp4"], []))

    def test_31_job_killed_overnight_is_finished_later_without_the_card(self):
        self.clip("A_1.MP4")
        process = self.start_run(FAKE_DELAY="1.5")
        self.wait_for(lambda: self.phase() == "converting", "never got to converting")
        os.killpg(process.pid, signal.SIGKILL)      # the laptop shut down
        process.wait()
        shutil.rmtree(self.card)
        self.wait_for(lambda: self.outputs() == ["A_1.mp4"], "the mini did not finish alone")
        self.assertEqual(json.loads(self.camsend("status").stdout)["unfinished"], 1)
        job = self.run_job()
        self.assertEqual((job["phase"], job["fetched"]), ("done", 1), job)
        self.assertEqual(self.local(), ["A_1.mp4"])
        self.assertEqual(json.loads(self.camsend("status").stdout)["unfinished"], 0)

    def test_31_failed_clip_is_not_left_unfinished(self):
        self.clip("A_1.MP4")
        self.run_job(FAKE_FAIL="A_1.MP4")
        self.assertEqual(json.loads(self.camsend("status").stdout)["unfinished"], 0)

    def test_32_video_deleted_on_the_mini_is_reported(self):
        self.clip("A_1.MP4")
        self.options += ["--fetch-to="]
        self.run_job()
        (self.dest / "A_1.mp4").unlink()
        self.options += [f"--fetch-to={self.home}"]
        job = self.run_job()
        self.assertEqual((job["phase"], job["failed"]), ("done", ["A_1.MP4"]), job)

    def test_32_full_laptop_disk_stops_with_its_own_error(self):
        self.clip("A_1.MP4")
        job = self.run_job(CAMSEND_RESERVE=str(10 ** 18))
        self.assertEqual((job["phase"], job["error"]), ("error", "local-space"), job)
        self.assertEqual(self.outputs(), ["A_1.mp4"])
        self.assertEqual(self.run_job()["fetched"], 1)

    def test_32_output_name_from_the_mini_cannot_leave_the_folder(self):
        clip = self.clip("A_1.MP4")
        self.jobs.mkdir(parents=True)
        (self.jobs / "ledger.tsv").write_text(
            f"{load_module().clip_id(clip)}\tA_1.MP4\t../../secret.mp4\n")
        (self.tmp / "secret.mp4").write_text("secret")
        (self.mini / "secret.mp4").write_text("secret")
        job = self.run_job()
        self.assertEqual(job["failed"], ["A_1.MP4"], job)
        self.assertEqual(self.local(), [])

    # any video file, not only the camera card

    def webm(self, name):
        path = self.tmp / "Downloads" / name
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(b"\x1a\x45\xdf\xa3 duration=13.4\nxxxx")
        return path

    def test_40_chosen_files_are_converted_instead_of_the_card(self):
        self.clip("A_1.MP4")
        video = self.webm("Привет $(touch pwned) 'x'.webm")
        before = video.read_bytes()
        self.camsend("run", str(video))
        job = self.job()
        self.assertEqual((job["phase"], job["total"], job["fetched"]), ("done", 1, 1), job)
        self.assertEqual(self.local(), ["Привет $(touch pwned) 'x'.mp4"])
        self.assertEqual(video.read_bytes(), before)
        self.assertEqual(list(self.tmp.rglob("pwned")), [])
        on_the_mini = (self.jobs / "ledger.tsv").read_text().split("\t")[2]
        self.assertRegex(on_the_mini, r"^[A-Za-z0-9][A-Za-z0-9._-]*\.mp4$")

    def test_40_start_passes_relative_files_on(self):
        video = self.webm("My talk.webm")
        subprocess.run([sys.executable, str(CAMSEND), *self.options, "start", video.name],
                       env=self.env, cwd=video.parent, timeout=30, check=True)
        self.wait_for(lambda: self.phase() == "done", "job never finished")
        self.assertEqual(self.local(), ["My talk.mp4"])

    def test_40_asking_again_for_a_deleted_file_brings_it_back(self):
        video = self.webm("talk.webm")
        self.camsend("run", str(video))
        (self.home / "talk.mp4").unlink()
        self.camsend("run", str(video))
        self.assertEqual((self.local(), self.encoded()), (["talk.mp4"], 2))
        self.camsend("run", str(video))            # and that one counts from now on
        self.assertEqual((self.job()["already"], self.encoded()), ([str(video)], 2))

    def test_40_other_files_are_skipped(self):
        notes = self.tmp / "notes.txt"
        notes.write_text("x")
        self.camsend("run", str(notes), str(self.webm("talk.webm")))
        self.assertEqual((self.job()["total"], self.job()["skipped"]), (1, 1))

    def test_40_text_disguised_as_webm_never_reaches_the_encoder(self):
        fake = self.webm("list.webm")
        fake.write_text("ffconcat version 1.0 duration=13.4\n")
        self.camsend("run", str(fake))
        self.assertEqual((self.job()["failed"], self.encoded()), (["list.webm"], 0))

    # any video, from anywhere

    def test_70_file_that_is_already_here_is_shown_not_silently_dropped(self):
        video = self.webm("talk.webm")
        self.camsend("run", str(video))
        self.camsend("run", str(video))
        job = self.job()
        self.assertEqual((job["phase"], job["total"], job["already"]), ("done", 0, [str(video)]), job)
        self.assertEqual([(f["name"], f["state"]) for f in job["files"]], [("talk.webm", "received")])
        self.assertGreater(job["files"][0]["output_size"], 0)
        self.assertEqual(self.encoded(), 1)

    def test_70_again_converts_it_once_more(self):
        video = self.webm("talk.webm")
        self.camsend("run", str(video))
        self.camsend("run", str(video))
        self.camsend("again")
        self.wait_for(lambda: self.job()["total"] == 1 and self.phase() == "done", "nothing ran")
        self.assertEqual(self.encoded(), 2)
        self.assertEqual(self.local(), ["talk.mp4", "talk_2.mp4"])

    def test_70_again_without_such_files_does_nothing(self):
        self.assertNotEqual(self.camsend("again").returncode, 0)
        self.assertIsNone(self.phase())

    def test_70_other_settings_mean_a_new_conversion(self):
        video = self.webm("talk.webm")
        self.camsend("run", str(video), "--bits=10")
        self.camsend("run", str(video))
        self.assertEqual((self.job()["converted"], self.encoded()), (1, 2))
        self.assertIn("hevc-8bit", self.log.read_text().splitlines()[1])

    def test_71_folder_is_searched_for_videos(self):
        self.webm("one.webm")
        folder = self.webm("two.webm").parent
        (folder / "trip").mkdir()
        self.clip("three.MP4", card=folder / "trip")
        self.clip(".hidden.mp4", card=folder)
        (folder / "notes.txt").write_text("x")
        self.camsend("run", str(folder))
        job = self.job()
        self.assertEqual((job["phase"], job["converted"], job["skipped"]), ("done", 3, 0), job)
        self.assertEqual(self.local(), ["one.mp4", "three.mp4", "two.mp4"])

    def test_71_own_results_inside_the_folder_are_left_alone(self):
        folder = self.webm("one.webm").parent
        self.options += [f"--fetch-to={folder}/CamSend"]
        self.camsend("run", str(folder))
        self.camsend("run", str(folder))
        self.assertEqual((self.job()["total"], self.encoded()), (0, 1))

    def test_71_folder_without_videos_says_so(self):
        (self.tmp / "empty").mkdir()
        self.camsend("run", str(self.tmp / "empty"))
        self.assertEqual(self.job()["error"], "no-video")

    def test_71_pick_folder(self):
        folder = self.webm("one.webm").parent
        picker = self.script("picker", f'#!/bin/bash\n[[ "$*" == *--directory* ]] && echo "{folder}"\n')
        self.camsend("pick-folder", CAMSEND_PICKER=str(picker))
        self.wait_for(lambda: self.phase() == "done", "job never finished")
        self.assertEqual(self.local(), ["one.mp4"])

    def test_72_other_containers_are_accepted(self):
        folder = self.tmp / "old"
        folder.mkdir()
        text = b" duration=13.4\n"
        (folder / "a.avi").write_bytes(b"RIFF\x01\x02\x03\x04AVI " + text)
        packet = b"\x47" + text.ljust(187, b".")
        (folder / "b.ts").write_bytes(packet * 4)
        (folder / "c.MTS").write_bytes((b"\0\0\0\0" + packet) * 4)
        (folder / "d.ts").write_bytes(b"G" + text * 40)      # only looks like a stream at first
        self.camsend("run", str(folder))
        job = self.job()
        self.assertEqual((job["converted"], job["failed"]), (3, ["d.ts"]), job)

    def test_72_real_ffprobe_reads_every_container(self):
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg:
            self.skipTest("needs ffmpeg")
        (self.bin / "ffprobe").unlink()
        self.script("forgeff", '#!/bin/bash\nwhile (($#)); do [[ $1 == --output ]] && out=$2; shift; done\n'
                    'ffmpeg -v error -y -f lavfi -i testsrc=d=2:s=64x64 -c:v libx265 '
                    '-x265-params log-level=none -tag:v hvc1 "$out"\n')
        folder = self.tmp / "real"
        folder.mkdir()
        names = ("a.avi", "b.ts", "c.m2ts", "d.mpg", "e.flv", "f.wmv", "g.3gp", "h.mkv", "i.webm", "j.mov")
        for name in names:
            codec = {"g.3gp": ["-c:v", "libx264"], "i.webm": ["-c:v", "libvpx-vp9"]}.get(name, [])
            subprocess.run([ffmpeg, "-v", "error", "-f", "lavfi", "-i", "testsrc=d=2:s=64x64",
                            *codec, str(folder / name)], check=True)
        self.camsend("run", str(folder))
        job = self.job()
        self.assertEqual((job["converted"], job["failed"]), (len(names), []), job)

    # speeds, both ways

    def test_80_both_speeds_stay_after_the_transfer(self):
        real = shutil.which("rsync")
        self.script("rsync", f'#!/bin/bash\n[[ $* == *--server* ]] && exec {real} "$@"\n{real} "$@" > /dev/null\nrc=$?\n'
                    'speed=40.00MB/s; [[ ${@: -2:1} == mini:* ]] && speed=10.00MB/s\n'
                    'echo "  2,000 100% $speed 0:00:01"\nexit $rc\n')
        self.clip("A_1.MP4")
        self.clip("A_2.MP4")
        self.assertEqual(self.run_job()["speeds"], {"sending": 40_000_000, "receiving": 10_000_000})

    def test_80_average_counts_big_files_for_more(self):
        module = load_module()
        module.STATE = self.tmp
        job = module.Job()
        job.set_files([("a", "a", 300, "waiting"), ("b", "b", 100, "waiting"), ("c", "c", 9, "waiting")])
        job.transfer("a", "sending")(100, 100)
        job.arrived("a", "queued", 300)            # 3 s
        self.assertEqual(job.data["speeds"]["sending"], 100)
        job.transfer("b", "sending")(50, 0)        # no reading yet: keep showing the last one
        self.assertEqual(job.data["speeds"]["sending"], 100)
        job.transfer("b", "sending")(100, 20)      # live
        self.assertEqual(job.data["speeds"]["sending"], 20)
        job.arrived("b", "queued", 100)            # 5 s
        self.assertEqual(job.data["speeds"]["sending"], 50)
        job.arrived("c", "queued", 9)              # was there already, nothing measured
        self.assertEqual(job.data["speeds"]["sending"], 50)

    # the file manager's context menu

    def nautilus(self):
        """The extension, with just enough of Nautilus around it."""
        import types
        launched = []
        gi = types.ModuleType("gi")
        gi.require_version = lambda *a: None
        repository = types.ModuleType("gi.repository")

        class Item:
            def __init__(self, name, label, icon=None):
                self.label = label

            def connect(self, _signal, callback, *args):
                self.activate = lambda: callback(self, *args)

        repository.GObject = types.SimpleNamespace(GObject=type("GObject", (), {}))
        repository.Nautilus = types.SimpleNamespace(
            MenuProvider=type("MenuProvider", (), {}), MenuItem=Item)
        repository.Gio = types.SimpleNamespace(
            Subprocess=types.SimpleNamespace(new=lambda argv, flags: launched.append(argv)),
            SubprocessFlags=types.SimpleNamespace(NONE=0))
        saved = {k: sys.modules.get(k) for k in ("gi", "gi.repository")}
        sys.modules.update({"gi": gi, "gi.repository": repository})
        try:
            path = PLUGIN / "nautilus/mac_mini_convert.py"
            loader = importlib.machinery.SourceFileLoader("mac_mini_convert", str(path))
            module = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
            loader.exec_module(module)
        finally:
            for name, value in saved.items():
                if value is None:
                    del sys.modules[name]
                else:
                    sys.modules[name] = value
        return module, launched

    @staticmethod
    def selected(path, mime="", folder=False):
        import types
        location = types.SimpleNamespace(get_path=lambda: path)
        return types.SimpleNamespace(is_directory=lambda: folder, get_mime_type=lambda: mime,
                                     get_location=lambda: location)

    def test_81_menu_sends_videos_and_folders_as_one_argument(self):
        module, launched = self.nautilus()
        paths = ["/v/a $(x) 'q' \"w\".webm", "/v/trip"]
        items = module.ConvertOnMacMini().get_file_items([
            self.selected(paths[0], "video/webm"), self.selected("/v/notes.txt", "text/plain"),
            self.selected(paths[1], "inode/directory", folder=True)])
        self.assertEqual(len(items), 1)
        items[0].activate()
        self.assertEqual(launched[0][:3], ["omarchy-shell", "yinon.camsend", "convert"])
        # An object: `qs ipc` takes an argument in [brackets] apart.
        self.assertEqual(json.loads(launched[0][3]), {"files": paths})
        self.assertEqual(len(launched[0]), 4)

    def test_81_menu_is_absent_without_videos(self):
        module, _ = self.nautilus()
        menu = module.ConvertOnMacMini()
        self.assertEqual(menu.get_file_items([self.selected("/v/notes.txt", "text/plain")]), [])
        self.assertEqual(menu.get_file_items([self.selected(None, "video/mp4")]), [])   # not on disk

    def test_81_menu_knows_every_format(self):
        module, _ = self.nautilus()
        self.assertEqual(set(module.VIDEO), set(load_module().VIDEO))

    def test_81_widget_takes_the_files(self):
        self.assertIn("function convert(request: string): void", (PLUGIN / "BarWidget.qml").read_text())

    # results are handed over: checked here, then deleted on the mini

    def on_mini(self):
        return sorted(p.name for p in self.dest.glob("*") if p.is_file())

    def test_90_result_is_deleted_on_the_mini_once_it_is_here(self):
        clip = self.clip("A_1.MP4")
        self.run_job()
        self.assertEqual((self.on_mini(), self.local()), ([], ["A_1.mp4"]))
        self.assertEqual((self.home / "A_1.mp4").read_bytes(), clip.read_bytes())
        self.assertEqual(self.run_job()["total"], 0)       # still known as done

    def corrupting_rsync(self, times):
        real, left = shutil.which("rsync"), self.tmp / "corrupt"
        left.write_text("x\n" * times)
        self.script("rsync", f"""#!/bin/bash
if [[ $* == *--server* ]]; then exec {real} "$@"; fi
{real} "$@" || exit
if [[ ${{@: -2:1}} == mini:* && -s {left} ]]; then
  sed -i 1d {left}; printf X | dd of="${{@: -1}}" conv=notrunc status=none
fi
""")

    def test_91_damaged_copy_is_noticed_and_fetched_again(self):
        clip = self.clip("A_1.MP4")
        self.corrupting_rsync(1)
        job = self.run_job()
        self.assertEqual((job["phase"], job["fetched"]), ("done", 1), job)
        self.assertEqual((self.home / "A_1.mp4").read_bytes(), clip.read_bytes())

    def test_91_result_stays_on_the_mini_if_it_cannot_be_verified(self):
        self.clip("A_1.MP4")
        self.corrupting_rsync(1000)
        job = self.run_job()
        self.assertEqual((job["phase"], job["error"]), ("error", "fetch"), job)
        self.assertEqual((self.on_mini(), self.local()), (["A_1.mp4"], []))

    def test_92_drop_deletes_only_the_file_it_was_told_about(self):
        self.worker("prepare")
        clip_id = "1-1-000000000abc"
        ledger, video = self.jobs / "ledger.tsv", self.dest / "a.mp4"
        video.write_text("12345")
        (self.mini / "b.mp4").write_text("12345")
        ledger.write_text(f"{clip_id}\ta.MP4\ta.mp4\t5\n")
        self.assertNotEqual(self.worker("drop", clip_id, "4").returncode, 0)       # it changed
        self.assertNotEqual(self.worker("drop", "2-2-000000000abc", "5").returncode, 0)
        self.assertTrue(video.exists())
        self.assertEqual(self.worker("drop", clip_id, "5").returncode, 0)
        self.assertFalse(video.exists())
        self.assertEqual(self.worker("drop", clip_id, "5").returncode, 0)          # already gone
        ledger.write_text(f"{clip_id}\ta.MP4\t../b.mp4\t5\n")
        self.assertNotEqual(self.worker("drop", clip_id, "5").returncode, 0)
        self.assertTrue((self.mini / "b.mp4").exists())

    def test_92_interrupted_between_receiving_and_deleting(self):
        clip = self.clip("A_1.MP4")
        ident = load_module().clip_id(clip)
        self.options += ["--fetch-to="]
        self.run_job()
        self.home.mkdir()
        shutil.copy2(self.dest / "A_1.mp4", self.home / "A_1.mp4")
        (self.cache / "wanted.json").write_text(json.dumps({ident: str(clip)}))
        (self.cache / "fetched.json").write_text(json.dumps({ident: str(self.home / "A_1.mp4")}))
        self.options += [f"--fetch-to={self.home}"]
        self.assertEqual(self.run_job()["phase"], "done")
        self.assertEqual((self.on_mini(), self.local()), ([], ["A_1.mp4"]))

    # more video than the mini has room for

    def small_disk(self, kib):
        """df on the mini, for a disk of that size; notes the least room there ever was."""
        self.lowest = self.tmp / "free.log"
        self.script("df", f"""#!/bin/bash
used=$(du -s --apparent-size -B1024 "${{@: -1}}" 2>/dev/null | cut -f1)
free=$(( {kib} - ${{used:-0}} ))
echo $free >> {self.lowest}
echo Filesystem; echo "disk {kib} 0 $free 0% /"
""")

    def test_93_too_much_for_the_mini_goes_over_in_batches(self):
        names = [f"A_{n}.MP4" for n in range(6)]
        for name in names:
            self.clip(name, payload=os.urandom(75_000).hex())       # about 150 KB
        self.small_disk(500)
        job = self.run_job()
        self.assertEqual((job["phase"], job["converted"], job["fetched"]), ("done", 6, 6), job)
        self.assertEqual(self.on_mini(), [])
        for name in names:
            self.assertEqual((self.home / name.lower().replace("a_", "A_")).read_bytes(),
                             (self.card / name).read_bytes())
        self.assertGreaterEqual(min(map(int, self.lowest.read_text().split())), 0)

    def test_93_a_file_that_can_never_fit_does_not_hold_up_the_rest(self):
        self.clip("A_big.MP4", payload="x" * 400_000)
        self.clip("B_small.MP4")
        self.small_disk(300)
        job = self.run_job(CAMSEND_GRACE="0.3")
        self.assertEqual((job["phase"], job["error"], job["detail"]), ("error", "space", "A_big.MP4"), job)
        self.assertEqual(self.local(), ["B_small.mp4"])
        self.assertEqual(json.loads(self.camsend("status").stdout)["unfinished"], 1)
        (self.bin / "df").unlink()                 # room was made
        job = self.run_job()
        self.assertEqual((job["phase"], self.local()), ("done", ["A_big.mp4", "B_small.mp4"]), job)

    def test_93_all_fits_then_nothing_waits(self):
        for n in range(3):
            self.clip(f"A_{n}.MP4")
        self.small_disk(100_000)
        self.assertEqual(self.run_job()["phase"], "done")

    # results straight onto an external drive

    def with_drives(self):
        module = load_module()
        module.DRIVES = [self.tmp / "drives"]
        return module

    def test_95_drive_that_is_not_mounted_is_never_written_to(self):
        self.clip("A_1.MP4")
        folder = self.tmp / "drives/SSD/Video"
        self.options += [f"--fetch-to={folder}"]
        job = self.run_job()
        self.assertEqual((job["phase"], job["error"], job["detail"]), ("error", "target-drive", "SSD"), job)
        self.assertFalse((self.tmp / "drives").exists())
        self.assertFalse(self.log.exists())             # said at once, not after the conversion
        target = json.loads(self.camsend("status").stdout)["target"]
        self.assertEqual((target["path"], target["offline"]), (str(folder), True))

    def test_95_mounted_drive_is_not_offline(self):
        from unittest import mock
        module, drives = self.with_drives(), self.tmp / "drives"
        with mock.patch.object(module.os.path, "ismount", lambda p: Path(p) == drives / "SSD"):
            self.assertEqual(module.offline(drives / "SSD/Video"), "")
            self.assertEqual(module.offline(drives / "SSD"), "")
            self.assertEqual(module.offline(drives / "Other/Video"), "Other")
        with mock.patch.object(module.os.path, "ismount", lambda p: Path(p) == drives):
            self.assertEqual(module.offline(drives / "SSD/Video"), "")      # /mnt itself
        self.assertEqual(module.offline(self.home), "")

    def test_95_result_on_an_unplugged_drive_is_not_converted_again(self):
        module = self.with_drives()
        video = self.webm("talk.webm")
        options = type("O", (), {"again": "", "bits": 8, "quality": 60})
        there = {"id": str(self.tmp / "drives/SSD/talk.mp4")}
        self.assertEqual(module.renew(options, {"id": video}, there), ({"id": video}, {}))
        here = {"id": str(self.home / "talk.mp4")}
        self.assertNotIn("id", module.renew(options, {"id": video}, here)[0])

    def test_95_drive_pulled_out_during_a_transfer(self):
        from unittest import mock
        module, folder = self.with_drives(), self.tmp / "drives/SSD"
        module.STATE = self.tmp
        mini = module.Mini("mini", "/x")
        mini.run = lambda line, **kw: subprocess.CompletedProcess([], 0, "5\n", "")
        present = [True]

        def pulled(*args):
            shutil.rmtree(folder)
            present[0] = False
            return ""

        mini.rsync = pulled
        with mock.patch.object(module.os.path, "ismount", lambda p: present[0]):
            with self.assertRaises(module.JobError) as caught:
                mini.fetch("a.mp4", "1-1-000000000abc", folder, "a", None)
        self.assertEqual((caught.exception.code, caught.exception.detail), ("target-drive", "SSD"))

    def test_95_names_a_windows_filesystem_refuses(self):
        module = load_module()
        self.assertEqual(module.portable_name('a: "b" <c>|d?*\\e. '), "a_ _b_ _c__d___e")
        self.assertEqual(module.portable_name("Моё видео 1"), "Моё видео 1")
        self.assertEqual(module.portable_name("..."), "video")

    def test_95_too_large_for_fat32(self):
        module = load_module()
        module.STATE = self.tmp
        module.filesystem = lambda path: "vfat"
        mini = module.Mini("mini", "/x")
        mini.run = lambda line, **kw: subprocess.CompletedProcess([], 0, f"{2**32}\n", "")
        with self.assertRaises(module.JobError) as caught:
            mini.fetch("a.mp4", "1-1-000000000abc", self.tmp, "a", None)
        self.assertEqual(caught.exception.code, "fat")

    def test_95_choosing_the_folder_prints_it(self):
        folder = self.tmp / "Chosen one"
        folder.mkdir()
        picker = self.script("picker", f'#!/bin/bash\necho "$*" > {self.tmp}/asked\necho "{folder}"\n')
        result = self.camsend("pick-target", CAMSEND_PICKER=str(picker))
        self.assertEqual(result.stdout.strip(), str(folder))
        self.assertIn("--directory", (self.tmp / "asked").read_text())
        self.assertIsNone(self.phase())
        self.assertEqual(self.camsend("pick-target", CAMSEND_PICKER="false").stdout, "")

    # one place for the settings, and a way to check them

    def test_96_settings_come_from_the_shell_configuration(self):
        (self.tmp / "shell.json").write_text(json.dumps({"bar": {"layout": {"right": [
            {"id": "other", "fetchTo": "/wrong"},
            {"id": "yinon.camsend", "fetchTo": str(self.tmp / "From config"), "bits": 10}]}}}))
        del self.options[self.options.index("--fetch-to"):]
        self.clip("A_1.MP4")
        self.assertEqual(self.run_job()["phase"], "done")
        self.assertTrue((self.tmp / "From config/A_1.mp4").exists())
        self.assertIn("--preset hevc-10bit", self.log.read_text())
        self.options += [f"--fetch-to={self.home}"]                     # the command line wins
        self.assertEqual(json.loads(self.camsend("status").stdout)["target"]["path"], str(self.home))

    def test_96_empty_fetch_to_leaves_results_on_the_mini(self):
        (self.tmp / "shell.json").write_text(json.dumps([{"id": "yinon.camsend", "fetchTo": ""}]))
        del self.options[self.options.index("--fetch-to"):]
        self.clip("A_1.MP4")
        self.run_job()
        self.assertEqual(self.on_mini(), ["A_1.mp4"])

    def test_96_damaged_shell_configuration_is_ignored(self):
        (self.tmp / "shell.json").write_text("{ nonsense")
        self.assertEqual(self.camsend("status").returncode, 0)

    def fake_ffmpeg(self):
        self.script("ffmpeg", "#!/bin/bash\necho ' V....D hevc_videotoolbox  VideoToolbox H.265'\n")
        self.script("forgeff", "#!/bin/bash\necho 'hevc-8bit or hevc-10bit'\n")
        return {"FORGEFF_FFMPEG_BINARY": str(self.bin / "ffmpeg")}

    def test_97_check_passes_when_all_is_in_place(self):
        result = self.camsend("check", **self.fake_ffmpeg())
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertNotIn("FAIL", result.stdout)
        self.assertFalse(self.home.exists())               # looks, changes nothing

    def test_97_check_names_everything_that_is_wrong(self):
        self.fake_ffmpeg()
        self.script("forgeff", "#!/bin/bash\necho 'telegram only'\n")
        self.options += ["--fetch-to", str(self.tmp / "drives/SSD"), "--dest", "/Volumes/NoSuchDrive/x"]
        result = self.camsend("check", FORGEFF_FFMPEG_BINARY="/nowhere/ffmpeg")
        self.assertEqual(result.returncode, 1)
        bad = [line for line in result.stdout.splitlines() if line.startswith("FAIL")]
        for word in ("SSD", "NoSuchDrive", "hevc-8bit", "/nowhere/ffmpeg"):
            self.assertTrue(any(word in line for line in bad), (word, result.stdout))

    def test_97_check_without_a_connection(self):
        self.connected.unlink()
        result = self.camsend("check")
        self.assertEqual(result.returncode, 1)
        self.assertRegex(result.stdout, r"FAIL.*mini")

    def test_98_notifications_follow_the_omarchy_language(self):
        told = self.tmp / "told"
        notify = self.script("notify", f'#!/bin/bash\necho "$*" >> "{told}"\n')
        self.clip("A_1.MP4")
        language = self.tmp / "language"
        for code, word in (("ru", "Конвертировано"), ("en", "Converted"), ("xx", "Converted")):
            language.write_text(code + "\n")
            told.unlink(missing_ok=True)
            self.camsend("run", str(self.webm(f"{code}.webm")), CAMSEND_NOTIFY=str(notify),
                         CAMSEND_LANGUAGE=str(language))
            self.assertIn(word, told.read_text())

    def test_98_nothing_personal_among_the_defaults(self):
        for path in ("camsend", "BarWidget.qml", "mini/camsend-worker", "nautilus/mac_mini_convert.py"):
            self.assertNotRegex((PLUGIN / path).read_text(), r"MEDIA_4TB|/home/|/Users/(?!Shared)")

    def test_99_worker_leaves_when_everything_was_already_over_there(self):
        clip = self.clip("A_1.MP4")
        folder = self.jobs / "inbox" / load_module().clip_id(clip)
        folder.mkdir(parents=True)
        shutil.copy2(clip, folder / clip.name)
        self.assertEqual(self.run_job()["phase"], "done")
        self.wait_for(lambda: "running\t0" in self.worker("status").stdout,
                      "the worker is still waiting for more", 5)

    def test_98_documentation_has_no_dead_ends(self):
        import re
        for name in ("README.md", "README.ru.md", "docs/guide.md", "docs/guide.ru.md", "docs/development.md"):
            page = PLUGIN / name
            for link in re.findall(r'(?:\]\(|src="|href=")([^)"]+)', page.read_text()):
                if link.startswith("http"):
                    continue
                target, _, anchor = link.partition("#")
                other = page.parent / target
                self.assertTrue(other.exists(), (name, link))
                if anchor:
                    heads = [re.sub(r"[^\w -]", "", h.lower()).replace(" ", "-")
                             for h in re.findall(r"^#+ (.+)$", other.read_text(), re.M)]
                    self.assertIn(anchor, heads, name)

    def test_98_both_languages_have_the_same_sections_and_commands(self):
        import re
        for english, russian in (("README.md", "README.ru.md"), ("docs/guide.md", "docs/guide.ru.md")):
            pages = [(PLUGIN / p).read_text() for p in (english, russian)]
            self.assertEqual(*[len(re.findall(r"^## ", p, re.M)) for p in pages])
            self.assertEqual(*[re.findall(r"^```.*?^```", p, re.M | re.S) for p in pages])

    def test_41_pick_starts_with_the_chosen_files(self):
        video = self.webm("My talk.webm")
        picker = self.script("picker", f'#!/bin/bash\necho "{video}"\n')
        self.camsend("pick", CAMSEND_PICKER=str(picker))
        self.wait_for(lambda: self.phase() == "done", "job never finished")
        self.assertEqual(self.local(), ["My talk.mp4"])

    def test_41_pick_cancelled_does_nothing(self):
        self.clip("A_1.MP4")
        self.camsend("pick", CAMSEND_PICKER="false")
        time.sleep(0.5)
        self.assertIsNone(self.phase())

    def test_42_second_job_is_refused_out_loud(self):
        self.clip("A_1.MP4")
        told = self.tmp / "told"
        notify = self.script("notify", f'#!/bin/bash\necho "$*" >> "{told}"\n')
        first = self.start_run(FAKE_DELAY="2")
        self.wait_for(lambda: self.phase() == "converting", "never got to converting")
        result = self.camsend("run", str(self.webm("talk.webm")), CAMSEND_NOTIFY=str(notify))
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue(told.exists())
        first.wait(20)

    # progress the widget can show

    def test_60_depth_is_a_setting(self):
        self.clip("A_1.MP4")
        self.options += ["--bits", "10"]
        self.run_job()
        self.assertIn("--preset hevc-10bit", self.log.read_text())

    def test_60_every_file_is_listed_with_its_result(self):
        self.clip("A_1.MP4")
        self.clip("A_2.MP4")
        job = self.run_job(FAKE_FAIL="A_2.MP4")
        size = (self.card / "A_1.MP4").stat().st_size
        self.assertEqual(
            [(f["name"], f["state"], f["size"], f["output_size"]) for f in job["files"]],
            [("A_1.MP4", "received", size, size), ("A_2.MP4", "failed", size, 0)])
        self.assertEqual(job["progress"], {"sent": 1, "converted": 1, "received": 1, "overall": 1})
        self.assertEqual(job["folder"], str(self.home))
        self.assertGreaterEqual(job["finished_at"], job["started_at"])

    def test_60_encoding_progress_is_live(self):
        self.clip("A_1.MP4")
        self.clip("A_2.MP4")
        process = self.start_run(FAKE_HOLD="2", FAKE_FAIL="none")
        self.wait_for(lambda: self.phase() == "converting" and self.job()["speed"], "no speed shown")
        job = self.job()
        self.assertEqual(job["speed"], 2.5)
        self.assertEqual((job["files"][0]["state"], job["files"][0]["percent"]), ("converting", 50))
        self.assertEqual(job["files"][1]["state"], "queued")
        self.assertAlmostEqual(job["progress"]["converted"], 0.25, 2)
        self.wait_for(lambda: self.job()["eta"], "no time estimate")
        process.wait(20)
        job = self.job()
        self.assertEqual((job["phase"], job["eta"], job["speed"]), ("done", None, 0), job)

    def test_60_estimate_survives_the_gap_between_two_files(self):
        module = load_module()
        module.STATE = self.tmp
        job = module.Job()
        job.set_files([(i, i, 100, "queued") for i in "abcd"])

        def poll(done, current):
            now = {"done": dict.fromkeys(done, ""), "failed": set(), "queued": {}, "sizes": {},
                   "current": current and {"id": current, "name": current, "percent": 0, "speed": 1}}
            job.update(current=now["current"])
            job.absorb(now)
            return job.data["eta"]

        poll("", "a")
        job.pace = (time.time() - 10, 0)           # as if ten seconds had passed
        self.assertEqual(poll("a", None), 30)      # one of four done, nothing running this instant
        self.assertEqual(poll("a", "b"), 30)
        job.update(waiting=True)
        self.assertIsNone(poll("a", "b"))

    def test_60_files_never_step_back(self):
        module = load_module()
        module.STATE = self.tmp
        job = module.Job()
        job.set_files([("a", "A.MP4", 10, "waiting")])
        job.file("a", state="received")
        job.file("a", state="converting", percent=5)      # a poll that was already on its way
        self.assertEqual(job.data["files"][0]["state"], "received")

    def test_60_progress_weighs_files_by_size(self):
        module = load_module()
        files = [dict(size=300, state="received", percent=0), dict(size=100, state="sending", percent=50)]
        progress = module.progress_of(files, True)
        self.assertEqual((progress["sent"], progress["converted"]), (0.875, 0.75))
        self.assertLess(progress["overall"], 1)
        self.assertEqual(module.progress_of([], True)["overall"], 0)
        done = [dict(size=1, state="converted", percent=0)]
        self.assertEqual(module.progress_of(done, False)["overall"], 1)

    def test_60_rsync_speed_is_read(self):
        read = load_module().transfer_speed
        self.assertEqual(read("  1,234,567  45%   38.20MB/s    0:00:12"), 38_200_000)
        self.assertEqual(read("        500   1%  900.00kB/s    0:00:12"), 900_000)
        self.assertEqual(read("sending incremental file list"), 0)

    def test_60_ledger_without_sizes_still_works(self):
        clip = self.clip("A_1.MP4")
        self.jobs.mkdir(parents=True)
        (self.jobs / "ledger.tsv").write_text(f"{load_module().clip_id(clip)}\tA_1.MP4\tA_1.mp4\n")
        shutil.copy2(clip, self.dest / "A_1.mp4")
        job = self.run_job()
        self.assertEqual((job["phase"], job["files"][0]["state"]), ("done", "received"), job)

    def test_60_every_file_state_has_a_text(self):
        for language in ("en", "ru"):
            strings = json.loads((PLUGIN / f"i18n/{language}.json").read_text())
            self.assertEqual([s for s in load_module().STATES if f"state.{s}" not in strings], [])

    def test_50_widget_is_always_on_the_bar(self):
        source = (PLUGIN / "BarWidget.qml").read_text()
        self.assertNotIn("visible: shown", source)
        self.assertIn('target: "yinon.camsend"', source)

    def test_50_every_error_and_phase_has_a_text(self):
        import re
        codes = set(re.findall(r'JobError\(\s*"([a-z-]+)"', CAMSEND.read_text()))
        codes |= {"drive", "busy", "internal", "interrupted"}
        for language in ("en", "ru"):
            strings = json.loads((PLUGIN / f"i18n/{language}.json").read_text())
            self.assertEqual([c for c in sorted(codes) if f"error.{c}" not in strings], [])
        keys = [set(json.loads((PLUGIN / f"i18n/{l}.json").read_text())) for l in ("en", "ru")]
        self.assertEqual(*keys)


if __name__ == "__main__":
    unittest.main()
