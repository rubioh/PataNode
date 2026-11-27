"""ImageAsset: file/folder resolution, alpha handling and index cycling."""

import moderngl
import numpy as np
import pytest
from PyQt5.QtGui import QColor, QImage

from program.textures.image_asset.image_asset import (
    DEFAULT_PATH,
    ImageAsset,
    list_images,
    load_image_rgba,
    portable_path,
    resolve_path,
)

WIN_SIZE = (64, 32)


@pytest.fixture(scope="module")
def ctx():
    try:
        context = moderngl.create_standalone_context()
    except Exception as error:
        pytest.skip(f"no usable GL context: {error}")
    yield context
    context.release()


def write_png(path, width, height, rgba):
    image = QImage(width, height, QImage.Format_RGBA8888)
    image.fill(QColor(*rgba))
    assert image.save(str(path))


@pytest.fixture
def folder(tmp_path):
    write_png(tmp_path / "b_half.png", 4, 2, (255, 0, 0, 128))
    write_png(tmp_path / "a_opaque.png", 4, 2, (0, 255, 0, 255))
    (tmp_path / "notes.txt").write_text("not an image")
    return tmp_path


def make_program(ctx, path):
    program = ImageAsset(ctx=ctx, win_size=WIN_SIZE)
    texture = ctx.texture(WIN_SIZE, 4, dtype="f4")
    program.connectFbos([ctx.framebuffer(color_attachments=[texture])])
    program.setPath(str(path))
    return program


def render_center(program, index):
    program.setCpuAdaptableParameters("program", "index", float(index))
    texture = program.render()
    pixels = np.frombuffer(texture.read(), dtype="f4").reshape(
        WIN_SIZE[1], WIN_SIZE[0], 4
    )
    return pixels[WIN_SIZE[1] // 2, WIN_SIZE[0] // 2]


def test_folder_lists_images_sorted_and_skips_other_files(folder):
    assert [p.name for p in list_images(folder)] == ["a_opaque.png", "b_half.png"]


def test_single_file_lists_itself(folder):
    assert [p.name for p in list_images(folder / "b_half.png")] == ["b_half.png"]


def test_missing_path_lists_nothing(tmp_path):
    assert list_images(tmp_path / "missing") == []


def test_default_folder_is_the_partner_assets():
    assert list_images(DEFAULT_PATH)


def test_repo_paths_are_stored_relative():
    assert portable_path(resolve_path(DEFAULT_PATH)) == DEFAULT_PATH


def test_load_premultiplies_alpha(folder):
    pixels = load_image_rgba(folder / "b_half.png")
    assert pixels.shape == (2, 4, 4)
    red, _, _, alpha = pixels[0, 0]
    assert alpha == 128
    assert abs(int(red) - 128) <= 1


def test_load_downscales_large_images(tmp_path):
    write_png(tmp_path / "big.png", 400, 100, (0, 0, 0, 255))
    assert load_image_rgba(tmp_path / "big.png", max_side=200).shape == (50, 200, 4)


def test_render_keeps_alpha_and_cycles_index(ctx, folder):
    program = make_program(ctx, folder)

    opaque = render_center(program, 0)
    np.testing.assert_allclose(opaque, [0, 1, 0, 1], atol=0.01)

    half = render_center(program, 1)
    np.testing.assert_allclose(half, [0.5, 0, 0, 0.5], atol=0.01)

    # Index wraps around the folder.
    np.testing.assert_allclose(render_center(program, 2), opaque, atol=0.01)
    program.release()


def test_opacity_fades_rgb_and_alpha_together(ctx, folder):
    program = make_program(ctx, folder / "a_opaque.png")
    program.opacity = 0.25
    np.testing.assert_allclose(render_center(program, 0), [0, 0.25, 0, 0.25], atol=0.01)
    program.release()


def test_missing_path_renders_transparent_with_status(ctx, tmp_path):
    program = make_program(ctx, tmp_path / "missing")
    np.testing.assert_allclose(render_center(program, 0), [0, 0, 0, 0])
    assert "No image found" in program.status
    program.release()


def test_path_survives_glsl_reload(ctx, folder):
    program = make_program(ctx, folder)
    render_center(program, 0)
    program.reloadProgramSafely()
    assert program.getCpuAdaptableParameters()["program"]["path"]["eval_function"][
        "value"
    ] == str(folder)
    program.release()


@pytest.fixture(scope="module")
def qapp():
    import os

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PyQt5.QtWidgets import QApplication

    yield QApplication.instance() or QApplication([])


def test_browser_lists_folder_and_preselects_current(qapp, folder):
    from program.textures.image_asset.asset_browser import AssetBrowser

    browser = AssetBrowser(folder, current_index=1, list_images=list_images)
    names = [browser.grid.item(i).text() for i in range(browser.grid.count())]
    assert names == ["a_opaque.png", "b_half.png"]
    assert browser.grid.currentRow() == 1
    browser.done(0)


def test_browser_accept_returns_folder_and_index(qapp, folder):
    from program.textures.image_asset.asset_browser import AssetBrowser

    browser = AssetBrowser(folder, list_images=list_images)
    browser.grid.setCurrentRow(1)
    browser.accept()
    assert browser.selected_path == folder
    assert browser.selected_index == 1


def test_browser_empty_folder_cannot_accept(qapp, tmp_path):
    from program.textures.image_asset.asset_browser import AssetBrowser

    browser = AssetBrowser(tmp_path, list_images=list_images)
    browser.accept()
    assert browser.selected_path is None
    browser.done(0)
