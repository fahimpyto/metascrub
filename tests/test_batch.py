import struct
import zlib

import pytest

from metascrub.batch import make_output_path, process_batch
from metascrub.detectors import detect_ai_image
from metascrub.png_cleaner import make_chunk, read_chunks, rebuild_png


def build_png(with_ai_chunk: bool = False) -> bytes:
    ihdr = make_chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0))
    idat = make_chunk(b"IDAT", zlib.compress(b"\x00\x00\x00"))
    iend = make_chunk(b"IEND", b"")
    chunks = [ihdr]
    if with_ai_chunk:
        chunks.append(make_chunk(b"tEXt", b"parameters\x00steps=20"))
    chunks.extend([idat, iend])
    return rebuild_png(chunks)


def _exif_chunk(path) -> bytes:
    chunks = read_chunks(path.read_bytes())
    exif_chunks = [cd for ct, cd, _ in chunks if ct == b"eXIf"]
    assert len(exif_chunks) == 1
    return exif_chunks[0]


class TestMakeOutputPath:
    def test_default_name(self, tmp_path):
        out = make_output_path(tmp_path, tmp_path / "photo.png")
        assert out.name == "photo_output.png"
        assert out.parent == tmp_path

    def test_existing_gets_numbered(self, tmp_path):
        (tmp_path / "photo_output.png").write_bytes(b"existing")
        assert make_output_path(tmp_path, tmp_path / "photo.png").name == "photo_output_1.png"
        (tmp_path / "photo_output_1.png").write_bytes(b"existing")
        assert make_output_path(tmp_path, tmp_path / "photo.png").name == "photo_output_2.png"

    def test_preserves_extension_case(self, tmp_path):
        out = make_output_path(tmp_path, tmp_path / "photo.JPG")
        assert out.name == "photo_output.JPG"


class TestProcessBatch:
    def test_clean_all_to_output(self, tmp_path):
        src = tmp_path / "src"
        src.mkdir()
        out = tmp_path / "output"
        files = []
        for name in ("one.png", "two.png"):
            f = src / name
            f.write_bytes(build_png(with_ai_chunk=True))
            files.append(f)

        results = process_batch(files, out, "clean")

        assert all(r.ok for r in results)
        assert [r.output.name for r in results] == ["one_output.png", "two_output.png"]
        for r in results:
            assert r.output.exists()
            assert r.output.parent == out
            assert detect_ai_image(r.output.read_bytes(), "png")["is_ai"] is False

        # Originals are never modified
        assert detect_ai_image((src / "one.png").read_bytes(), "png")["is_ai"] is True

    def test_duplicate_source_names_get_numbered(self, tmp_path):
        a = tmp_path / "a"
        b = tmp_path / "b"
        a.mkdir()
        b.mkdir()
        (a / "photo.png").write_bytes(build_png())
        (b / "photo.png").write_bytes(build_png())
        out = tmp_path / "output"

        results = process_batch([a / "photo.png", b / "photo.png"], out, "clean")

        assert [r.output.name for r in results] == ["photo_output.png", "photo_output_1.png"]
        assert len(list(out.iterdir())) == 2

    def test_existing_outputs_get_numbered(self, tmp_path):
        src = tmp_path / "photo.png"
        src.write_bytes(build_png())
        out = tmp_path / "output"
        out.mkdir()
        (out / "photo_output.png").write_bytes(b"existing")

        results = process_batch([src], out, "clean")

        assert results[0].output.name == "photo_output_1.png"
        assert (out / "photo_output.png").read_bytes() == b"existing"

    def test_error_does_not_stop_batch(self, tmp_path):
        good = tmp_path / "good.png"
        good.write_bytes(build_png())
        bad = tmp_path / "bad.png"
        bad.write_bytes(b"not a png")

        results = process_batch([bad, good], tmp_path / "output", "clean")

        assert results[0].ok is False
        assert results[0].output is None
        assert results[0].error
        assert results[1].ok is True
        assert results[1].output.exists()

    def test_progress_callback(self, tmp_path):
        files = []
        for name in ("a.png", "b.png"):
            f = tmp_path / name
            f.write_bytes(build_png())
            files.append(f)

        calls = []
        process_batch(
            files, tmp_path / "output", "clean",
            on_progress=lambda i, total, r: calls.append((i, total, r.source.name)),
        )
        assert calls == [(1, 2, "a.png"), (2, 2, "b.png")]

    @pytest.mark.parametrize("action", ["organic", "design", "custom"])
    def test_metadata_injection_actions(self, tmp_path, action):
        src = tmp_path / "photo.png"
        src.write_bytes(build_png())
        params = {"make": "TestCam", "model": "Model X"} if action == "custom" else None

        results = process_batch([src], tmp_path / "output", action, custom_params=params)

        assert results[0].ok
        exif = _exif_chunk(results[0].output)
        if action == "custom":
            assert b"TestCam" in exif
            assert b"Model X" in exif

    def test_custom_applied_to_every_image(self, tmp_path):
        files = []
        for name in ("a.png", "b.png"):
            f = tmp_path / name
            f.write_bytes(build_png())
            files.append(f)

        results = process_batch(
            files, tmp_path / "output", "custom",
            custom_params={"make": "BatchCam"},
        )

        assert all(r.ok for r in results)
        for r in results:
            assert b"BatchCam" in _exif_chunk(r.output)

    def test_jpeg_and_webp_batch(self, tmp_path):
        from PIL import Image
        src = tmp_path / "src"
        src.mkdir()
        jpg = src / "pic.jpg"
        Image.new("RGB", (4, 4), "red").save(jpg)
        webp = src / "pic.webp"
        Image.new("RGB", (4, 4), "blue").save(webp)

        results = process_batch([jpg, webp], tmp_path / "output", "clean")

        assert all(r.ok for r in results)
        assert [r.output.name for r in results] == ["pic_output.jpg", "pic_output.webp"]

    def test_unsupported_file_reports_error(self, tmp_path):
        f = tmp_path / "notes.txt"
        f.write_text("hello")
        results = process_batch([f], tmp_path / "output", "clean")
        assert results[0].ok is False
        assert "Unsupported" in results[0].error

    def test_unknown_action_raises(self, tmp_path):
        with pytest.raises(ValueError):
            process_batch([], tmp_path, "bogus")

    def test_empty_batch(self, tmp_path):
        assert process_batch([], tmp_path / "output", "clean") == []
