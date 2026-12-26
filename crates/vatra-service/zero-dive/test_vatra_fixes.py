"""python -m pytest crates/vatra-service/zero-dive/test_vatra_fixes.py, in an environment with requirements.txt and pytest"""
from types import SimpleNamespace

import pytest

import vatra_fixes as fixes
from zerodive import agent, runner
from zerodive.script import parse

fixes.apply()


@pytest.mark.parametrize("heard, meant", [
    ("openchess.com", "open chess.com"), ("OpenChess.com, the website.", "Open Chess.com, the website."), ("Open chess dot com.", "Open chess.com."),
    ("Chess.com", "Open Chess.com"), ("Play a match.", "Play a match."), ("Put a dot on the map", "Put a dot on the map"), ("Reopen the file", "Reopen the file")])
def test_tidy(heard, meant):
    assert fixes.tidy(heard) == meant


@pytest.mark.parametrize("task, site", [
    ("Open chess.com, the website.", "chess.com"), ("go to www.chess.com please", "www.chess.com"), ("Chess.com", "chess.com"),
    ("Open chess.com and start a game", ""), ("Open Discord.", ""), ("Close chess.com", ""), ("Is chess.com open?", "")])
def test_only_a_plain_visit_skips_the_ai(task, site):
    assert fixes.site_of(task) == site


@pytest.mark.parametrize("task, closes", [("Open chess.com", False), ("Not chess.", False), ("Close this tab", True), ("quit Spotify", True)])
def test_nothing_is_closed_unasked(monkeypatch, task, closes):
    r = object.__new__(runner.Runner)
    r.task = task
    monkeypatch.setattr(runner.Runner, "do_close", lambda self, a: runner.Result("ok", "closed"), raising=False)
    try:
        result = r.run(parse('close tab "YouTube"'))
        refused = result.note == fixes.NOT_ASKED
    except AttributeError:               # it got past the rule, into the real runner that this test does not have
        refused = False
    assert refused is not closes


@pytest.mark.parametrize("name, y, refused", [("Close", 20, True), ("Close", 400, False), ("Close tab", 30, True), ("Play", 20, False)])
def test_the_x_of_a_tab_is_not_clicked_unasked(monkeypatch, name, y, refused):
    scene = SimpleNamespace(window=SimpleNamespace(rect=(0, 0, 1000, 800)))
    r = SimpleNamespace(task="Play a match", _clicking=True)
    cell = dict(zip(runner.Runner._place.__code__.co_freevars, runner.Runner._place.__closure__))["place"]
    monkeypatch.setattr(cell, "cell_contents", lambda self, *a: (10, y, SimpleNamespace(name=name), scene))
    if refused:
        with pytest.raises(runner.Miss):
            runner.Runner._place(r, None)
    else:
        assert runner.Runner._place(r, None)[1] == y


def test_a_site_is_opened_without_the_ai():
    done = []
    a = SimpleNamespace(_window_at_work=lambda: 0, out=SimpleNamespace(), _do=lambda x: done.append(x.raw) or runner.Result("ok"))
    assert agent.Agent._quick(a, "Open chess dot com") and done == ['open "https://chess.com"'] and a.out.status == "done"


def test_noise_cannot_become_a_command():
    hint = fixes.Whisper.HINT
    assert fixes.echoes("Netflix, Twitch.tv, Spotify", hint) and not fixes.echoes("Open Spotify, please", hint) and not fixes.echoes("Spotify.", hint)
    assert not fixes._CLOSES.search(hint) and not fixes.re.search(r"\b(?:open|click|play|search|press|type|start|scroll)\b", hint, fixes.re.I)


def test_a_loop_is_noticed():
    assert fixes.stuck("YouTube.com, Twitter.com, Twitter.com, Twitter.com, Twitter.com") and fixes.stuck("Shhhhhhhhhhh")
    assert not fixes.stuck("Press down, down, down") and not fixes.stuck("No, no, not that one")
