"""Choosing weigh-ins, uploading them and confirming they arrived."""

import struct
from types import SimpleNamespace

import pytest
from garminconnect import Garmin

from vesync_garmin import cli, schedule
from vesync_garmin.garmin import GarminAccount, UploadError
from vesync_garmin.readings import Reading, composition
from vesync_garmin.sync import Delivered, MemberError, select, sync

T = 1_798_000_000
DAY = 86400
FULL = Reading(T, 75.3, impedance=520, height_cm=180, age=30, gender="2")


class FakeGarmin(Garmin):
    """The real library, with its HTTP calls replaced by an in-memory Garmin."""

    def __init__(self, existing=(), *, slow=0, reply=None):
        super().__init__()
        self.stored = list(existing)
        self.slow = slow  # how many lookups after an upload miss it
        self.posts = []
        self.reply = reply or {"detailedImportResult": {"failures": []}}
        self.client = SimpleNamespace(post=self._post)

    def _post(self, _sub, url, json=None, files=None, api=True):
        self.posts.append((url, json, files))
        if json:
            self.stored.append(T)
        else:
            fit = files["file"][1]
            self.stored += [r[0] for r in weight_records(fit)]
        body = self.reply
        return SimpleNamespace(json=lambda: body, status_code=204, content=b"", text="")

    def get_weigh_ins(self, start, end):
        if self.posts and self.slow:
            self.slow -= 1
            return {"dailyWeightSummaries": []}
        entries = [{"timestampGMT": t * 1000, "weight": 75300} for t in self.stored]
        return {"dailyWeightSummaries": [{"allWeightMetrics": entries}]}


def weight_records(fit: bytes):
    """(epoch seconds, kg, fat %) from the weight records of a FIT file."""
    data, position, sizes, found = fit[fit[0] : -2], 0, {}, []
    while position < len(data):
        header = data[position]
        position += 1
        local = header & 0x0F
        if header & 0x40:
            number, count = struct.unpack_from("<HB", data, position + 2)
            fields = [data[position + 5 + 3 * i : position + 8 + 3 * i] for i in range(count)]
            sizes[local] = (number, sum(f[1] for f in fields))
            position += 5 + 3 * count
        else:
            number, size = sizes[local]
            if number == 30:  # weight_scale
                when, kg, fat = struct.unpack_from("<IHH", data, position)
                found.append((when + 631065600, kg / 100, fat / 100))
            position += size
    return found


def run(api, readings, tmp_path, body_of=composition, **kwargs):
    delivered = Delivered(tmp_path / "delivered.json")
    return sync(
        readings, GarminAccount(api), delivered, body_of, wait=lambda _: None, **kwargs
    )


def test_uploads_weight_and_body_composition(tmp_path):
    api = FakeGarmin()
    result = run(api, [FULL], tmp_path)
    assert result.uploaded == [FULL]
    fit = api.posts[0][2]["file"][1]
    assert weight_records(fit) == [(T, 75.3, 15.5)]


def test_uploads_plain_weight_without_impedance(tmp_path):
    api = FakeGarmin()
    result = run(api, [Reading(T, 75.3)], tmp_path)
    assert len(result.uploaded) == 1
    payload = api.posts[0][1]
    assert (payload["value"], payload["unitKey"]) == (75.3, "kg")
    assert payload["gmtTimestamp"].startswith("2026-12-23T04:26:40")


def test_second_run_uploads_nothing(tmp_path):
    api = FakeGarmin()
    run(api, [FULL], tmp_path)
    assert run(api, [FULL], tmp_path).uploaded == []
    assert len(api.posts) == 1


def test_skips_weigh_ins_garmin_already_has(tmp_path):
    api = FakeGarmin(existing=[T + 60])
    assert run(api, [FULL], tmp_path).already_there == [FULL]
    assert api.posts == []


def test_weigh_in_deleted_from_garmin_stays_deleted(tmp_path):
    api = FakeGarmin()
    run(api, [FULL], tmp_path)
    api.stored.clear()
    run(api, [FULL], tmp_path)
    assert len(api.posts) == 1


def test_waits_for_garmin_to_show_the_upload(tmp_path):
    assert run(FakeGarmin(slow=3), [FULL], tmp_path).uploaded == [FULL]


def test_unconfirmed_upload_is_checked_again_not_resent(tmp_path):
    api = FakeGarmin(slow=6)
    assert run(api, [FULL], tmp_path).unconfirmed == [FULL]
    assert run(api, [FULL], tmp_path).already_there == [FULL]
    assert len(api.posts) == 1


def test_rejected_upload_is_an_error_and_not_recorded(tmp_path):
    api = FakeGarmin(reply={"detailedImportResult": {"failures": [{"messages": []}]}})
    with pytest.raises(UploadError):
        run(api, [FULL], tmp_path)
    assert not (tmp_path / "delivered.json").exists()


def test_dry_run_changes_nothing(tmp_path):
    api = FakeGarmin(existing=[T - DAY])
    old = Reading(T - DAY, 76)
    result = run(api, [old, FULL], tmp_path, dry_run=True)
    assert result.would_upload == [FULL]
    assert api.posts == []
    assert not (tmp_path / "delivered.json").exists()


def test_select_never_mixes_people():
    mine, theirs = Reading(T, 75), Reading(T + 1, 60, member="42")
    assert select([mine, theirs], "main", 0) == [mine]
    assert select([mine], None, T + 1) == []
    with pytest.raises(MemberError):
        select([mine, theirs], None, 0)


def test_composition():
    body = composition(FULL)
    assert (body.bmi, body.body_fat_pct, body.muscle_kg, body.bone_kg) == (
        23.24, 15.5, 60.45, 3.18,
    )
    assert composition(Reading(T, 75.3, impedance=520)) is None


def test_launchd_job_runs_this_package(tmp_path):
    job = schedule.plist(9, 0, tmp_path / "sync.log")
    assert job["ProgramArguments"][1:] == ["-m", "vesync_garmin", "sync", "--scheduled"]
    assert job["StartCalendarInterval"] == {"Hour": 9, "Minute": 0}


def test_failed_scheduled_sync_notifies(monkeypatch):
    messages = []
    monkeypatch.setattr(schedule, "notify", messages.append)
    monkeypatch.setattr(cli, "load_config", dict)
    args = cli.parser().parse_args(["sync", "--scheduled"])
    with pytest.raises(cli.VeSyncLoginError):
        cli.run_scheduled(args)
    assert messages == ["VeSync: Not logged in to VeSync. Open " + cli.INSTALLER + " to log in again."]


def test_env_file_is_read_literally_and_does_not_override(tmp_path, monkeypatch):
    monkeypatch.setenv("VESYNC_EMAIL", "already@example.com")
    monkeypatch.setenv("VESYNC_PASSWORD", "x")
    monkeypatch.delenv("VESYNC_PASSWORD")
    env = tmp_path / ".env"
    env.write_text("VESYNC_EMAIL=file@example.com\nVESYNC_PASSWORD='pa$HOME#1'\n")
    env.chmod(0o600)
    cli.load_env(env)
    assert cli.os.environ["VESYNC_EMAIL"] == "already@example.com"
    assert cli.os.environ["VESYNC_PASSWORD"] == "pa$HOME#1"


@pytest.mark.skipif(schedule.WINDOWS, reason="no mode bits")
def test_env_file_others_can_read_is_refused(tmp_path):
    env = tmp_path / ".env"
    env.write_text("VESYNC_PASSWORD=x\n")
    env.chmod(0o644)
    with pytest.raises(SystemExit, match="chmod 600"):
        cli.load_env(env)


@pytest.fixture
def setup(monkeypatch):
    """Run `setup` with typed answers. Returns what it did, in order."""
    done = []
    monkeypatch.setattr(schedule, "SUPPORTED", True)
    monkeypatch.setattr(schedule, "installed", lambda: False)
    monkeypatch.setattr(schedule, "uninstall", lambda: done.append("off"))
    monkeypatch.setattr(cli, "load_config", dict)
    monkeypatch.setattr(cli, "login_vesync", lambda _: done.append("vesync"))
    monkeypatch.setattr(cli, "login_garmin", lambda: done.append("garmin"))
    monkeypatch.setattr(
        cli, "cmd_sync", lambda a: done.append("preview" if a.dry_run else "sync")
    )
    monkeypatch.setattr(cli, "cmd_install", lambda a: done.append(f"{a.at:%H:%M}"))

    def run(*answers):
        typed = iter(answers)
        monkeypatch.setattr("builtins.input", lambda _: next(typed))
        try:
            cli.cmd_setup(None)
        except SystemExit:
            done.append("stopped")
        return done

    return run


def test_setup_does_everything(setup):
    assert setup("") == ["vesync", "garmin", "preview", "sync", "09:00"]


def test_setup_sends_nothing_without_a_yes(setup):
    assert setup("n") == ["vesync", "garmin", "preview", "stopped"]


def test_setup_can_turn_the_sync_off(setup, monkeypatch):
    monkeypatch.setattr(schedule, "installed", lambda: True)
    assert setup("off") == ["off"]


@pytest.mark.skipif(
    not (schedule.WINDOWS and cli.os.getenv("CI")), reason="changes Task Scheduler"
)
def test_windows_task_is_created_and_removed(tmp_path):
    schedule.install(7, 30, tmp_path / "sync.log")
    try:
        query = ["schtasks", "/query", "/tn", schedule.TASK, "/xml"]
        task = cli.subprocess.run(query, check=True, capture_output=True, text=True).stdout
        assert "T07:30:00" in task
        assert "pythonw.exe" in task
        assert schedule.installed()
    finally:
        assert schedule.uninstall()
    assert not schedule.installed()


@pytest.mark.skipif(not schedule.WINDOWS, reason="needs pythonw")
def test_windows_sync_without_a_console_writes_the_log(tmp_path):
    program = cli.Path(cli.sys.executable).with_name("pythonw.exe")
    environment = cli.os.environ | {"LOCALAPPDATA": str(tmp_path)}
    cli.subprocess.run([program, *schedule.ARGUMENTS], env=environment, timeout=90)
    log = (tmp_path / "vesync-garmin" / "sync.log").read_text(encoding="utf-8")
    assert "Not logged in to VeSync" in log
