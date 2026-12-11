"""Offline checks for the template asset CLI; production processing is unchanged."""

import hashlib
import os
import socket
import sys
from io import BytesIO

import pytest
from PIL import Image

from app.modules.media import processing
from scripts.prepare_template_assets import _target, main, prepare_asset, prepare_directory


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    monkeypatch.setattr(socket.socket, "connect", lambda *args: pytest.fail("Network is forbidden"))


def photograph(path, size=(1280, 640), mode="RGB"):
    stream = BytesIO()
    Image.new(mode, size, (120, 100, 80, 100) if mode == "RGBA" else (120, 100, 80)).save(stream, "PNG")
    content = stream.getvalue()
    path.write_bytes(content)
    return content


def test_outputs_match_the_existing_processor_and_reuse_does_not_recompress(tmp_path, monkeypatch):
    output = tmp_path / "template"
    originals = output / "originals"
    originals.mkdir(parents=True)
    source = originals / "editorial.png"
    content = photograph(source)
    _, _, expected = processing.image_variants(content, "image/png")
    result = prepare_asset(source, output)
    assert result["source"] == "originals/editorial.png"
    assert result["sourceSha256"] == hashlib.sha256(content).hexdigest()
    assert set(result["variants"]) == {"display", "medium", "thumbnail"}
    names = {"display": "editorial.webp", "medium": "editorial-medium.webp", "thumbnail": "editorial-thumbnail.webp"}
    for name, value in expected.items():
        assert (output / names[name]).read_bytes() == value["content"]
        assert result["variants"][name]["file"] == names[name]
    modified = {name: (output / name).stat().st_mtime_ns for name in names.values()}
    monkeypatch.setattr(processing, "image_variants", lambda *args: pytest.fail("Fresh derivatives were recompressed"))
    assert prepare_asset(source, output)["reused"] is True
    assert {name: (output / name).stat().st_mtime_ns for name in names.values()} == modified
    assert source.read_bytes() == content


def test_transparent_small_source_is_preserved_and_not_upscaled(tmp_path):
    originals = tmp_path / "originals"
    originals.mkdir()
    source = originals / "transparent.png"
    content = photograph(source, (32, 48), "RGBA")
    result = prepare_asset(source, tmp_path)
    assert set(result["variants"]) == {"display", "thumbnail"}
    with Image.open(tmp_path / "transparent.webp") as image:
        assert image.size == (32, 48)
        assert image.mode == "RGBA"
        assert image.getpixel((0, 0))[3] == 100
    assert source.read_bytes() == content


def test_same_directory_name_collisions_and_stale_occupied_files_are_rejected(tmp_path):
    source = tmp_path / "originals"
    source.mkdir()
    original = source / "photo.png"
    photograph(original)
    with pytest.raises(ValueError, match="must differ"):
        list(prepare_directory(source, source))
    (source / "photo.jpg").write_bytes(b"conflicting-name")
    with pytest.raises(ValueError, match="conflicting"):
        list(prepare_directory(source, tmp_path))
    (source / "photo.jpg").unlink()
    occupied = tmp_path / "photo.webp"
    occupied.write_bytes(b"existing-user-file")
    os.utime(occupied, ns=(1, 1))
    with pytest.raises(FileExistsError, match="stale/partial"):
        prepare_asset(original, tmp_path)
    assert occupied.read_bytes() == b"existing-user-file"
    assert not (tmp_path / "photo-thumbnail.webp").exists()


def test_destination_paths_cannot_escape_output_root(tmp_path):
    output = tmp_path / "output"
    output.mkdir()
    with pytest.raises(ValueError, match="escapes"):
        _target(output, "../outside", "display")


def test_cli_prints_only_reusable_metadata_and_detects_cross_variant_name_collisions(tmp_path, monkeypatch, capsys):
    source = tmp_path / "originals"
    source.mkdir()
    photograph(source / "hero.png", (64, 80))
    output = tmp_path / "output"
    monkeypatch.setattr(
        sys, "argv", ["prepare_template_assets.py", "--source-dir", str(source), "--output-dir", str(output)]
    )
    assert main() == 0
    import json

    result = json.loads(capsys.readouterr().out)
    assert result["source"] == "hero.png"
    assert result["variants"]["display"]["file"] == "hero.webp"
    assert sorted(path.name for path in output.iterdir()) == ["hero-thumbnail.webp", "hero.webp"]
    photograph(source / "hero-thumbnail.png", (64, 80))
    with pytest.raises(ValueError, match="conflicting derivative"):
        list(prepare_directory(source, output))


def test_destination_symlink_cannot_escape_output_root(tmp_path):
    source = tmp_path / "originals"
    source.mkdir()
    photograph(source / "photo.png")
    output = tmp_path / "output"
    output.mkdir()
    other = tmp_path / "unrelated.webp"
    other.write_bytes(b"preserve")
    try:
        (output / "photo.webp").symlink_to(other)
    except OSError:
        pytest.skip("Symlinks require privileges on this Windows host")
    with pytest.raises(ValueError, match="escapes"):
        prepare_asset(source / "photo.png", output)
    assert other.read_bytes() == b"preserve"
