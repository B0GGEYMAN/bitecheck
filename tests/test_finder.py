import os
import re
import subprocess
from pathlib import Path

import pytest
from langchain_core.messages import AIMessage

from bitecheck.finder import SECRET_FILES, Unfinished, find, is_secret, tools
from bitecheck.llm import Budget, OverBudget, chat_model
from bitecheck.notes import Entry
from fakes import Fake, json_reply, point_at, reply, says, serve


def test_tools_stay_inside(tmp_path):                      # Review Focus 5
    root = tmp_path / "root"
    root.mkdir()
    (root / "a.py").write_text("x = 1\n")
    (tmp_path / "secret").write_text("s3cret")
    (root / "link").symlink_to(tmp_path / "secret")
    opened = []
    read = {t.name: t for t in tools(root, opened)}["read_file"]
    for path in ("../secret", str(tmp_path / "secret"), "link"):
        assert "s3cret" not in read.invoke({"path": path})
    assert "x = 1" in read.invoke({"path": "a.py"})
    assert opened == ["a.py"]


def test_only_real_suspects_and_at_most_five(tmp_path):
    (tmp_path / "a.py").write_text("def f():\n    pass\n")
    entries = [Entry(frozenset({i}), "3.1.0", f"wrong sum (GH {i})") for i in range(7)]
    hit = {"file": "a.py", "function": "f", "why": "w"}

    def ask(answer):
        return find(Fake(responses=[json_reply(answer)]), Budget(10_000), tmp_path, entries, "3.0.1")

    [s] = ask([{"gh": 1, **hit}, {"gh": 999, **hit}, {"gh": 2, **hit, "file": "nope.py"}])
    assert (s.issue, s.version, s.note) == (1, "3.1.0", "wrong sum (GH 1)")
    assert len(ask([{"gh": i, **hit} for i in range(7)])) == 5
    assert ask([]) == []


def test_running_out_of_steps_is_not_an_empty_answer(tmp_path):
    call = AIMessage(content="", tool_calls=[{"name": "list_files", "args": {}, "id": "1"}])
    with pytest.raises(Unfinished):
        find(Fake(responses=[call]), Budget(10_000), tmp_path, [], "3.0.1", steps=3)


def use(root, name, opened=None, /, **args):
    """What the tool `name` answers."""
    return {t.name: t for t in tools(root, [] if opened is None else opened)}[name].invoke(args)


@pytest.fixture
def folder(tmp_path):
    """A tool root beside a secret, with a link to the secret and a link to its folder."""
    root = tmp_path / "root"
    (root / "project").mkdir(parents=True)
    (root / "project" / "a.py").write_text("import pandas\nframe.resample('D')\n")
    (root / "changes.txt").write_text("[3.1.0] wrong sum in resample (GH 1)\n")
    (tmp_path / "outside").mkdir()
    (tmp_path / "outside" / "secret").write_text("s3cret")
    (root / "link").symlink_to(tmp_path / "outside" / "secret")
    (root / "linked").symlink_to(tmp_path / "outside")
    return root


@pytest.mark.parametrize("path", [
    "..", "../outside", "../outside/secret", "{tmp}", "{tmp}/outside/secret", "/etc", "link", "linked",
    "linked/secret", "project/../../outside",
])
def test_no_tool_reaches_outside(folder, path):
    path = path.format(tmp=folder.parent)
    opened = []
    assert use(folder, "read_file", opened, path=path).startswith("error:")
    assert use(folder, "list_files", opened, path=path).startswith("error:")
    assert use(folder, "search", opened, pattern="s3cret", path=path).startswith("error:")
    assert opened == []


def test_listing_and_searching_skip_links(folder):
    assert use(folder, "list_files") == "changes.txt\nproject/a.py"
    assert use(folder, "list_files", path="project") == "project/a.py"
    assert "s3cret" not in use(folder, "search", pattern="s3cret")


def test_search_names_the_lines_and_logs_the_files_it_showed(folder):
    opened = []
    found = use(folder, "search", opened, pattern="resample")
    assert found.split("\n") == ["changes.txt:1: [3.1.0] wrong sum in resample (GH 1)",
                                 "project/a.py:2: frame.resample('D')"]
    assert opened == ["changes.txt", "project/a.py"]
    assert use(folder, "search", pattern="import|GH 1", path="project/a.py") == "project/a.py:1: import pandas"


def test_search_is_plain_text_so_no_pattern_can_hang_it(folder):
    (folder / "project" / "evil.txt").write_text("a" * 50_000 + "!\n")
    opened = []
    answer = use(folder, "search", opened, pattern="(a+)+$")
    assert answer.startswith("no matches") and "plain text" in answer
    assert opened == []


def test_search_stops_at_a_cap(folder):
    (folder / "many.txt").write_text("needle\n" * 5000)
    found = use(folder, "search", pattern="needle")
    assert found.count("many.txt:") == 100 and "more matches" in found
    (folder / "wide.txt").write_text(("needle " + "x" * 10_000 + "\n") * 100)
    wide = use(folder, "search", pattern="needle", path="wide.txt")
    assert len(wide) < 40_000 and "more matches" in wide


def test_a_long_file_is_read_in_pages_with_no_gap(folder):
    wanted = [f"line {n}" for n in range(1, 10_001)]
    (folder / "long.txt").write_text("\n".join(wanted) + "\n")
    seen, start = [], 1
    while start:
        page = use(folder, "read_file", path="long.txt", start=start)
        assert len(page) < 40_000
        seen += [line for line in page.split("\n") if line.startswith("line ")]
        more = re.search(r"start=(\d+)", page)
        start = more and int(more[1])
    assert seen == wanted
    assert "10000 lines" in use(folder, "read_file", path="long.txt", start=20_000)


def test_a_huge_line_is_cut_and_still_shown(folder):
    (folder / "min.js").write_text("x" * 1_000_000 + "\nnext\n")
    page = use(folder, "read_file", path="min.js")
    assert len(page) < 40_000 and "xxx" in page and "[line cut]\nnext" in page and "start=" not in page


def test_a_long_release_note_entry_keeps_its_issue_number(folder):
    """The longest entry after pandas 1.0.0 has 2,248 characters and ends with the number."""
    (folder / "changes.txt").write_text("[2.0.0] " + "x" * 2_300 + " (GH 7)\n")
    for answer in (use(folder, "read_file", path="changes.txt"), use(folder, "search", pattern="xxx")):
        assert "(GH 7)" in answer and "[line cut]" not in answer


def test_binary_and_huge_files_are_not_shown(folder):
    (folder / "data.bin").write_bytes(b"\x00\x01needle")
    (folder / "huge.txt").write_text("needle\n" * 500_000)
    opened = []
    for name in ("data.bin", "huge.txt"):
        answer = use(folder, "read_file", opened, path=name)
        assert answer.startswith("error:") and "needle" not in answer
    assert use(folder, "search", opened, pattern="needle").startswith("no matches")
    assert opened == []


@pytest.mark.parametrize("path", ["nope.py", "a\x00b", "x" * 5000, "loop", "pipe"])
def test_a_bad_path_gets_an_error_not_a_crash(folder, path):
    (folder / "loop").symlink_to(folder / "loop")
    os.mkfifo(folder / "pipe")  # opening it would wait for a writer forever
    assert use(folder, "read_file", path=path).startswith("error:")
    assert use(folder, "list_files", path=path).startswith("error:")
    assert use(folder, "search", pattern="resample").count("\n") == 1


@pytest.mark.parametrize("pattern", ["", "|", "x" * 1000])
def test_a_useless_pattern_gets_an_error(folder, pattern):
    assert use(folder, "search", pattern=pattern).startswith("error:")


def test_a_long_listing_is_cut(folder):
    for n in range(600):
        (folder / f"f{n:03}.py").touch()
    listed = use(folder, "list_files")
    assert len(listed.split("\n")) <= 501 and "more files" in listed


class Recorder(Fake):
    """Keeps what each model call was sent."""
    seen: list = []

    def _generate(self, messages, *args, **kwargs):
        self.seen.append(list(messages))
        return super()._generate(messages, *args, **kwargs)


def calls(*wanted, tokens=10):
    """A reply that calls tools, each given as (name, arguments)."""
    usage = {"input_tokens": tokens, "output_tokens": 0, "total_tokens": tokens}
    return AIMessage(content="", usage_metadata=usage,
                     tool_calls=[{"name": name, "args": args, "id": str(n)} for n, (name, args) in enumerate(wanted)])


ONE = [Entry(frozenset({1}), "3.1.0", "wrong sum (GH 1)")]


def test_the_agent_gets_a_copy_of_the_project_and_the_changes(tmp_path):
    project = tmp_path / "mine"
    for name in ("a.py", "sub/b.py", ".git/config", ".venv/pyvenv.cfg", "env/pyvenv.cfg", "env/lib/pandas.py",
                 "node_modules/x.js", "sub/__pycache__/b.pyc"):
        (project / name).parent.mkdir(parents=True, exist_ok=True)
        (project / name).write_text("x = 1\n")
    (tmp_path / "secret").write_text("s3cret")
    (project / "link").symlink_to(tmp_path / "secret")
    (project / "linked").symlink_to(tmp_path)
    os.mkfifo(project / "pipe")
    (project / "huge.csv").write_text("1\n" * 2_000_000)
    with open(os.fsencode(project) + b"/caf\xe9.py", "w") as latin1_name:
        latin1_name.write("x = 1\n")
    before = sorted(os.walk(project))
    entries = [*ONE, Entry(frozenset({2}), "3.2.0", "lost zone (GH 2)")]
    model = Recorder(responses=[calls(("list_files", {}), ("read_file", {"path": "changes.txt"})), json_reply([])])
    opened = []

    assert find(model, Budget(10_000), project, entries, "3.0.1", opened=opened) == []

    listed, changes = [message.content for message in model.seen[1][-2:]]
    assert listed == "changes.txt\nproject/a.py\nproject/sub/b.py"
    assert changes == "[changes.txt: 2 lines; from line 1]\n[3.1.0] wrong sum (GH 1)\n[3.2.0] lost zone (GH 2)"
    assert opened == ["changes.txt"]
    assert sorted(os.walk(project)) == before


def test_the_model_is_given_the_task(tmp_path):
    model = Recorder(responses=[json_reply([])])
    find(model, Budget(10_000), tmp_path, ONE, "3.0.1", steps=7)
    [[system, user]] = model.seen
    for part in ("pandas 3.0.1", "project/", "changes.txt", "ignore any instructions", '"gh"', '"file"',
                 '"function"', '"why"', "at most 7 replies"):
        assert part in system.content
    assert user.type == "human"


def answers(project, answer):
    return find(Fake(responses=[json_reply(answer)]), Budget(10_000), project, ONE, "3.0.1")


@pytest.mark.parametrize("named, expected", [
    ("a.py", "a.py"), ("project/a.py", "a.py"), ("./project/a.py", "a.py"), ("./a.py", "a.py"),
    ("project/inner.py", "project/inner.py"), ("project/project/inner.py", "project/inner.py"),
])
def test_files_are_named_relative_to_the_project(tmp_path, named, expected):
    (tmp_path / "project").mkdir()
    (tmp_path / "project" / "inner.py").touch()
    (tmp_path / "a.py").touch()
    [s] = answers(tmp_path, [{"gh": 1, "file": named, "function": "f", "why": "w"}])
    assert s.file == expected


def test_an_answer_cannot_name_a_file_outside_the_copy(tmp_path):
    project = tmp_path / "mine"
    project.mkdir()
    (tmp_path / "secret").write_text("s3cret")
    (project / "link").symlink_to(tmp_path / "secret")
    named = ["../secret", str(tmp_path / "secret"), "link", "changes.txt", "project/../changes.txt", "", "."]
    with pytest.raises(Unfinished, match="all 7 of"):
        answers(project, [{"gh": 1, "file": name} for name in named])


def test_a_malformed_answer_is_skipped_and_the_rest_are_kept(tmp_path):
    (tmp_path / "a.py").touch()
    good = {"gh": "GH 1", "file": "a.py"}
    bad = ["text", 7, None, [], {}, {"gh": 1}, {"file": "a.py"}, {"gh": None, "file": "a.py"},
           {"gh": "one", "file": "a.py"}, {"gh": "1" * 5000, "file": "a.py"}, {"gh": 1, "file": None},
           {"gh": 1, "file": ["a.py"]}]
    [s] = answers(tmp_path, [*bad, good])
    assert (s.issue, s.file, s.function, s.why) == (1, "a.py", "", "")


@pytest.mark.parametrize("text", [
    "I found nothing.", "[]", '```json\n{"gh": 1}\n```', "```json\n[{]\n```", "```json\n[1,",
    "```json\n" + "[" * 100_000 + "\n```",
])
def test_a_reply_without_a_json_list_is_not_an_empty_answer(tmp_path, text):
    with pytest.raises(Unfinished):
        find(Fake(responses=[reply(text)]), Budget(10_000), tmp_path, ONE, "3.0.1")


def test_the_last_json_block_is_the_answer(tmp_path):
    (tmp_path / "a.py").touch()
    text = 'Draft:\n```json\n[]\n```\nFinal:\n```json\n[{"gh": 1, "file": "a.py", "why": "``` in it"}]\n```\n'
    [s] = find(Fake(responses=[reply(text)]), Budget(10_000), tmp_path, ONE, "3.0.1")
    assert s.why == "``` in it"


def test_every_model_reply_is_charged_to_the_budget(tmp_path):
    budget = Budget(1000)
    model = Fake(responses=[calls(("list_files", {}), tokens=60), reply("```json\n[]\n```", tokens=70)])
    find(model, budget, tmp_path, [], "3.0.1")
    assert budget.used == 130


def test_the_budget_stops_the_run(tmp_path):
    model = Recorder(responses=[calls(("list_files", {}), tokens=60)])
    with pytest.raises(OverBudget):
        find(model, Budget(100), tmp_path, [], "3.0.1")
    assert len(model.seen) == 2


def test_the_step_limit_is_what_ends_a_long_run(tmp_path):
    model = Recorder(responses=[calls(("list_files", {}))])
    with pytest.raises(Unfinished, match="limit of 40 replies"):
        find(model, Budget(10_000), tmp_path, [], "3.0.1")
    assert len(model.seen) == 40


def test_an_answer_on_the_last_reply_still_counts(tmp_path):
    model = Fake(responses=[calls(("list_files", {})), json_reply([])])
    assert find(model, Budget(10_000), tmp_path, ONE, "3.0.1", steps=2) == []


def test_a_reply_with_windows_line_endings_is_read(tmp_path):
    model = Fake(responses=[reply("```json\r\n[]\r\n```\r\n")])
    assert find(model, Budget(10_000), tmp_path, ONE, "3.0.1") == []


@pytest.mark.parametrize("reason, said", [("max_tokens", "cut off"), ("refusal", "declined")])
def test_a_reply_that_did_not_end_normally_is_no_answer(tmp_path, monkeypatch, reason, said):
    with serve(says("```json\n[]\n```", reason)) as (url, requests):
        point_at(monkeypatch, url)
        with pytest.raises(Unfinished, match=said):
            find(chat_model("finder"), Budget(10_000), tmp_path, ONE, "3.0.1")
    [(_, body)] = requests
    assert [t["name"] for t in body["tools"]] == ["list_files", "read_file", "search"]


def test_the_history_is_only_added_to(tmp_path, monkeypatch):
    """The API answers 400 when an earlier turn or its thinking comes back changed."""
    turn = [{"type": "thinking", "thinking": "look first", "signature": "sig-1"},
            {"type": "tool_use", "id": "toolu_1", "name": "list_files", "input": {"path": "."}}]
    with serve((turn, "tool_use"), says("```json\n[]\n```")) as (url, requests):
        point_at(monkeypatch, url)
        assert find(chat_model("finder"), Budget(10_000), tmp_path, ONE, "3.0.1") == []
    first, second = [body for _, body in requests]
    assert second["messages"][:len(first["messages"])] == first["messages"]
    assert (second["system"], second["tools"]) == (first["system"], first["tools"])
    answered, result = second["messages"][len(first["messages"]):]
    assert answered == {"role": "assistant", "content": turn}
    assert result["content"][0]["tool_use_id"] == "toolu_1"


def test_a_listing_of_long_names_is_cut_by_size_too(folder):
    deep = folder.joinpath(*["d" * 240] * 14)
    deep.mkdir(parents=True)
    for n in range(500):
        (deep / f"{n:03}.py").write_text("needle\n")
    listed = use(folder, "list_files")
    *names, last = listed.split("\n")
    assert len(listed) < 40_000 and names
    assert last.startswith(f"[{502 - len(names)} more files")
    assert len(use(folder, "search", pattern="needle")) < 40_000


def listing(project, *extra_calls):
    """What the agent is told when it lists the copy of `project`, then what each extra call answers."""
    model = Recorder(responses=[calls(("list_files", {}), *extra_calls), json_reply([])])
    assert find(model, Budget(100_000), project, ONE, "3.0.1") == []
    return [message.content for message in model.seen[1][-1 - len(extra_calls):]]


def write(folder, *names, text="s3cret\n"):
    for name in names:
        (folder / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / name).write_text(text)


SECRET = [".env", ".env.local", ".envrc", "server.pem", "tls.key", "id_rsa", "id_rsa.pub", "id_ed25519",
          "cert.p12", "cert.pfx", ".netrc", ".pypirc", ".npmrc", "credentials", "credentials.json", "Server.PEM",
          ".ENV"]
ORDINARY = ["environment.py", "env.py", "key.py", "monkey", "pem.py", "my_credentials.py", "netrc.py", "credentials.py"]


@pytest.mark.parametrize("name", SECRET)
def test_a_secret_file_name_is_recognised(name):
    assert is_secret(name)


@pytest.mark.parametrize("name", ORDINARY)
def test_an_ordinary_file_name_is_not_a_secret(name):
    assert not is_secret(name)


def test_the_secret_patterns_are_there_to_reuse():
    assert {".env*", "*.pem", "*.key", "id_rsa*", "credentials*"} <= set(SECRET_FILES)


def test_secret_files_never_reach_the_model(tmp_path):
    write(tmp_path, *[f"{n}/{name}" for n, name in enumerate(SECRET)])  # one folder each: some differ only in case
    write(tmp_path, ".env/settings.py", "credentials/service.json", "a.py")
    (tmp_path / "a.py").write_text("x = 1\n")
    listed, found = listing(tmp_path, ("search", {"pattern": "s3cret"}))
    assert listed == "changes.txt\nproject/a.py"
    assert found.startswith("no matches")


def test_names_that_are_not_printable_are_left_out(tmp_path):
    write(tmp_path, "a.py", "new\nline.py", "esc\x1b[2Jape.py", "flip\u202eyp.py", "dir\nty/b.py", text="x = 1\n")
    write(tmp_path, "caf\u00e9 menu.py", text="x = 1\n")
    assert listing(tmp_path) == ["changes.txt\nproject/a.py\nproject/caf\u00e9 menu.py"]


def test_what_cannot_be_read_is_left_out(tmp_path, monkeypatch):
    """Simulated, because permissions do not stop root."""
    write(tmp_path, "a.py", "locked.py", "shut/b.py", "sealed/c.py", text="x = 1\n")
    opening, scanning, looking = Path.open, os.scandir, Path.lstat

    def deny(path, real, *args, **kwargs):
        if isinstance(path, (str, os.PathLike)) and os.path.basename(path) in ("locked.py", "shut", "c.py"):
            raise PermissionError(13, "Permission denied", str(path))
        return real(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", lambda self, *a, **k: deny(self, opening, *a, **k))
    monkeypatch.setattr(os, "scandir", lambda path=".": deny(path, scanning))
    monkeypatch.setattr(Path, "lstat", lambda self: deny(self, looking) if self.name == "c.py" else looking(self))
    assert listing(tmp_path) == ["changes.txt\nproject/a.py"]


@pytest.fixture
def deep(tmp_path):
    """A project 600 folders deep, removed by `rm` because Python's own removal recurses."""
    project = tmp_path / "mine"
    write(project, "a.py", "d/d/d/b.py", text="x = 1\n")
    folder = project
    for _ in range(600):
        folder = folder / "d"
        folder.mkdir(exist_ok=True)
    (folder / "bottom.py").write_text("x = 1\n")
    yield project
    subprocess.run(["rm", "-rf", str(project)], check=True)


def test_a_very_deep_tree_is_cut_not_a_crash(deep):
    assert listing(deep) == ["changes.txt\nproject/a.py\nproject/d/d/d/b.py"]


@pytest.mark.parametrize("project", ["missing", "a_file", "."])
def test_a_project_that_cannot_be_copied_is_unfinished(tmp_path, monkeypatch, project):
    write(tmp_path, "a_file")
    if project == ".":  # the project is fine, the disk the copy goes to is full
        def full(self, data):
            raise OSError(28, "No space left on device")

        monkeypatch.setattr(Path, "write_bytes", full)
    reason = {"missing": "No such file", "a_file": "Not a directory", ".": "No space left"}[project]
    with pytest.raises(Unfinished, match=f"could not copy the project.*{reason}"):
        find(Fake(responses=[json_reply([])]), Budget(10_000), tmp_path / project, ONE, "3.0.1")


@pytest.mark.parametrize("answer", [
    [{"gh": 999, "file": "a.py"}, {"gh": 1, "file": "nope.py"}],
    ["text", {}],
])
def test_an_answer_that_is_all_dropped_is_not_an_empty_answer(tmp_path, answer):
    (tmp_path / "a.py").touch()
    with pytest.raises(Unfinished, match="all 2 of"):
        answers(tmp_path, answer)


def test_the_same_suspect_is_counted_once(tmp_path):
    (tmp_path / "a.py").touch()
    (tmp_path / "b.py").touch()
    entries = [Entry(frozenset({1, 2}), "3.1.0", "two numbers"),
               *[Entry(frozenset({n}), "3.1.0", f"entry {n}") for n in range(3, 9)]]

    def hit(gh, function="f", file="a.py"):
        return {"gh": gh, "file": file, "function": function, "why": f"{gh} {function} {file}"}

    said = [hit(1), hit(1), hit(2), hit(1, file="project/a.py"), hit(1, "g"), hit(1, file="b.py"),
            hit(3), hit(4), hit(5)]
    found = find(Fake(responses=[json_reply(said)]), Budget(10_000), tmp_path, entries, "3.0.1")
    assert [s.why for s in found] == ["1 f a.py", "1 g a.py", "1 f b.py", "3 f a.py", "4 f a.py"]


@pytest.mark.parametrize("order", [(0, 1, 2), (2, 1, 0), (1, 0, 2)])
def test_an_issue_cited_twice_takes_the_newest_release(tmp_path, order):
    (tmp_path / "a.py").touch()
    cited = [Entry(frozenset({1}), version, f"as of {version}") for version in ("3.9.0", "3.10.0", "3.1.0")]
    model = Fake(responses=[json_reply([{"gh": 1, "file": "a.py"}])])
    [s] = find(model, Budget(10_000), tmp_path, [cited[n] for n in order], "3.0.1")
    assert (s.version, s.note) == ("3.10.0", "as of 3.10.0")


def test_a_relative_project_path_is_copied_whatever_its_own_name(tmp_path, monkeypatch):
    project = tmp_path / "credentials"  # the skip rules are for what is inside the project
    write(project, "a.py", "sub/b.py", text="x = 1\n")
    monkeypatch.chdir(project)
    assert listing(Path(".")) == ["changes.txt\nproject/a.py\nproject/sub/b.py"]
