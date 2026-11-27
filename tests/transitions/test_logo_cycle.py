"""Logo Cycle: partner scheduling, the timer, and the control window."""

import random
from pathlib import Path
from types import SimpleNamespace

import moderngl
import pytest
from PyQt5.QtGui import QColor, QImage

from program.transitions.logo_cycle.logo_cycle import LogoCycle
from program.transitions.logo_cycle.schedule import LogoSchedule, parse_effects
from program.transitions.switch.switch import MODES

WIN_SIZE = (32, 18)

GROUPS = [
    ("arkose", [Path("a1"), Path("a2"), Path("a3")]),
    ("pcl", [Path("p1"), Path("p2")]),
    ("sportiva", [Path("s1")]),
]


# Schedule ------------------------------------------------------------------


def test_sequence_walks_partners_in_order_and_rotates_variants():
    schedule = LogoSchedule(GROUPS, shuffle=False)
    shown = [schedule.next() for _ in range(6)]
    assert [name for name, _ in shown] == ["arkose", "pcl", "sportiva"] * 2
    assert [str(p) for _, p in shown] == ["a1", "p1", "s1", "a2", "p2", "s1"]


def test_shuffle_shows_every_partner_each_round_never_twice_in_a_row():
    schedule = LogoSchedule(GROUPS, shuffle=True, rng=random.Random(1))
    names = [schedule.next()[0] for _ in range(300)]
    for start in range(0, 300, 3):
        assert sorted(names[start : start + 3]) == ["arkose", "pcl", "sportiva"]
    assert all(a != b for a, b in zip(names, names[1:]))


def test_random_variant_never_repeats_a_partners_last_logo():
    schedule = LogoSchedule(
        GROUPS, shuffle=False, random_variant=True, rng=random.Random(2)
    )
    arkose = [
        str(p) for name, p in (schedule.next() for _ in range(300)) if name == "arkose"
    ]
    assert set(arkose) == {"a1", "a2", "a3"}
    assert all(a != b for a, b in zip(arkose, arkose[1:]))


def test_empty_schedule_has_nothing_to_show():
    assert LogoSchedule([]).next() is None


def test_parse_effects_accepts_names_numbers_and_all():
    assert parse_effects("all", MODES) == list(range(len(MODES)))
    assert parse_effects("zoom, 3 dissolve", MODES) == [1, 3, MODES.index("dissolve")]
    assert parse_effects("nonsense 99", MODES) == list(range(len(MODES)))


# Cycle on GL ---------------------------------------------------------------


@pytest.fixture(scope="module")
def ctx():
    try:
        context = moderngl.create_standalone_context()
    except Exception as error:
        pytest.skip(f"no usable GL context: {error}")
    yield context
    context.release()


@pytest.fixture
def partners(tmp_path):
    for partner, colours in {"a": ["red", "green"], "b": ["blue"]}.items():
        folder = tmp_path / partner
        folder.mkdir()
        for colour in colours:
            image = QImage(4, 4, QImage.Format_RGBA8888)
            image.fill(QColor(colour))
            assert image.save(str(folder / f"{colour}.png"))
    return tmp_path


@pytest.fixture
def cycle(ctx, partners):
    now = [0.0]
    program = LogoCycle(ctx=ctx, win_size=WIN_SIZE)
    program.clock = lambda: now[0]
    fbos = [
        ctx.framebuffer(color_attachments=[ctx.texture(WIN_SIZE, 4, dtype="f4")])
        for _ in range(3)
    ]
    program.connectFbos(fbos)
    program.setPath(str(partners))
    program.setSetting("shuffle", 0.0)
    program.setSetting("hold", 2.0)
    program.setSetting("duration", 1.0)
    program.setFixedEffects(0)
    yield program, now
    program.release()


def advance(cycle, seconds, step=0.25):
    program, now = cycle
    for _ in range(int(seconds / step)):
        now[0] += step
        program.render()


def test_holds_then_switches_to_the_next_partner(cycle):
    program, _ = cycle
    program.render()
    assert program.showing[0] == "a"

    advance(cycle, 1.75)
    assert not program.switching and program.showing[0] == "a"

    advance(cycle, 0.5)
    assert program.switching and 0.0 <= program.t < 1.0

    advance(cycle, 1.0)
    assert not program.switching
    assert program.showing[0] == "b"
    assert program.t == 0.0


def test_switch_now_skips_the_hold(cycle):
    program, _ = cycle
    program.render()
    program.switchNow()
    advance(cycle, 0.25)
    assert program.switching


def test_fixed_effects_are_saved_as_expressions(cycle):
    program, _ = cycle
    program.setFixedEffects(MODES.index("slide"), MODES.index("iris"))
    assert program.fixedEffects() == (MODES.index("slide"), MODES.index("iris"))
    assert program.setting("random_effects") == 0.0

    program.setFixedEffects(MODES.index("zoom"))
    assert program.fixedEffects() == (MODES.index("zoom"), None)


def test_random_effects_draw_from_the_pool(cycle):
    program, _ = cycle
    program.setRandomEffects()
    program.setSetting("effects", "dissolve scanline")
    allowed = {MODES.index("dissolve"), MODES.index("scanline")}
    program.render()
    for _ in range(10):
        program.switchNow()
        advance(cycle, 1.5)
        assert int(program.mode) in allowed and int(program.mode_b) in allowed
    assert program.fixedEffects() is None


def test_missing_folder_reports_status(cycle, tmp_path):
    program, _ = cycle
    program.setPath(str(tmp_path / "missing"))
    program.render()
    assert program.showing is None and "No image found" in program.status


def test_settings_survive_glsl_reload(cycle):
    program, _ = cycle
    program.setSetting("hold", 7.5)
    program.reloadProgramSafely()
    assert program.setting("hold") == 7.5


# Control window ------------------------------------------------------------


@pytest.fixture(scope="module")
def qapp():
    import os

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PyQt5.QtWidgets import QApplication

    yield QApplication.instance() or QApplication([])


def test_window_click_fixes_effects_and_switches(qapp, cycle):
    from program.transitions.logo_cycle.cycle_window import LogoCycleWindow

    program, _ = cycle
    program.render()
    window = LogoCycleWindow(SimpleNamespace(program=program))

    window.leave_list.setCurrentRow(MODES.index("scanline"))
    window.arrive_list.setCurrentRow(MODES.index("dissolve") + 1)
    window.onEffectClicked()
    assert program.fixedEffects() == (MODES.index("scanline"), MODES.index("dissolve"))

    advance(cycle, 0.25)
    assert program.switching

    window.random_box.setChecked(True)
    assert program.setting("random_effects") == 1.0
    window.close()


def test_window_unticking_effects_narrows_the_random_pool(qapp, cycle):
    from PyQt5.QtCore import Qt

    from program.transitions.logo_cycle.cycle_window import LogoCycleWindow

    program, _ = cycle
    window = LogoCycleWindow(SimpleNamespace(program=program))
    for index in range(len(MODES)):
        keep = MODES[index] in ("zoom", "iris")
        window.leave_list.item(index).setCheckState(
            Qt.Checked if keep else Qt.Unchecked
        )
    assert program.setting("effects") == "zoom iris"
    window.close()
