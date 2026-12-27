import os
import re

import pytest
from langchain_core.messages import AIMessage

from bitecheck.finder import Unfinished, find, tools
from bitecheck.llm import Budget, OverBudget, chat_model
from bitecheck.notes import Entry
from fakes import Fake, json_reply, reply, serve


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
    assert answers(project, [{"gh": 1, "file": name} for name in named]) == []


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
    with pytest.raises(Unfinished):
        find(model, Budget(10_000), tmp_path, [], "3.0.1")
    assert len(model.seen) == 40


def test_a_draft_in_the_thinking_is_not_the_answer(tmp_path):
    draft = "<think>\nA first try:\n```json\n[]\n```\nbut I have not read it all.\n</think>\n\n"
    with pytest.raises(Unfinished):
        find(Fake(responses=[reply(draft + "I cannot tell.")]), Budget(10_000), tmp_path, ONE, "3.0.1")
    (tmp_path / "a.py").touch()
    open_fence = 'Start with\n```json\n[\n</think>\n\n```json\n[{"gh": 1, "file": "a.py"}]\n```'
    [s] = find(Fake(responses=[reply(open_fence)]), Budget(10_000), tmp_path, ONE, "3.0.1")
    assert s.issue == 1


def test_a_reply_with_windows_line_endings_is_read(tmp_path):
    model = Fake(responses=[reply("```json\r\n[]\r\n```\r\n")])
    assert find(model, Budget(10_000), tmp_path, ONE, "3.0.1") == []


def test_the_real_client_is_offered_the_tools_and_a_cut_off_reply_is_no_answer(tmp_path, monkeypatch):
    with serve("```json\n[]\n```\nOn second thought", finish_reason="length") as (url, requests):
        monkeypatch.setenv("BITECHECK_FINDER_MODEL", "Qwen/Qwen3.5-27B")
        monkeypatch.setenv("BITECHECK_BASE_URL", url)
        monkeypatch.setenv("BITECHECK_API_KEY", "not-a-key")
        with pytest.raises(Unfinished, match="cut off"):
            find(chat_model("finder"), Budget(10_000), tmp_path, ONE, "3.0.1")
    [(_, body)] = requests
    assert [t["function"]["name"] for t in body["tools"]] == ["list_files", "read_file", "search"]
