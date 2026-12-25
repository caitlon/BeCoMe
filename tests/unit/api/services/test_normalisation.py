"""Tests for the normalisation of a photo before it is stored."""

import time
import zlib
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from itertools import islice
from unittest.mock import MagicMock

import pytest
from PIL import (
    Image,
    ImageChops,
    ImageOps,
    ImageSequence,
    ImageStat,
    JpegImagePlugin,
    PngImagePlugin,
)

from api.services.storage.normalisation import UnreadableImageError, normalise_image
from api.services.storage.validation import validate_image_dimensions

JPEG, PNG, GIF, WEBP = "image/jpeg", "image/png", "image/gif", "image/webp"
MARK = b"zz-marker-zz"  # planted in every block that is not part of the picture
ICC = b"stand-in colour profile"
COLOURS = [(200, 30, 30), (30, 180, 30), (30, 30, 200), (220, 210, 40)]
GIF_PROFILE = b"\x21\xff\x0bICCRGBG1012" + bytes((len(ICC),)) + ICC + b"\0"
# A plain text block behind its control extension, which gives it a delay of 99.
PLAIN_TEXT = b"\x21\xf9\x04\0\x63\0\0\0\x21\x01\x0c" + bytes(12) + b"\x0c" + MARK + b"\0"


def _picture(mode: str = "RGB", turn: int = 0) -> Image.Image:
    """A 32x16 picture of four flat quadrants, so a turn or a flip shows."""
    image = Image.new("RGB", (32, 16))
    for index, (left, top) in enumerate([(0, 0), (16, 0), (0, 8), (16, 8)]):
        image.paste(COLOURS[(index + turn) % 4], (left, top, left + 16, top + 8))
    return image.convert(mode)


def _see_through() -> Image.Image:
    image = _picture("P")
    image.info["transparency"] = bytes((0, 128))
    return image


def _exif(orientation: int = 1) -> bytes:
    exif = Image.Exif()
    exif[0x010E], exif[0x0112] = MARK.decode(), orientation  # description, orientation
    return exif.tobytes()


def _save(image: Image.Image, image_format: str, **options: object) -> bytes:
    buffer = BytesIO()
    image.save(buffer, format=image_format, **options)
    return buffer.getvalue()


def _segment(code: int, payload: bytes) -> bytes:
    return bytes((0xFF, code)) + (len(payload) + 2).to_bytes(2) + payload


def _png_chunk(name: bytes, data: bytes) -> bytes:
    return len(data).to_bytes(4) + name + data + zlib.crc32(name + data).to_bytes(4)


def _riff_chunk(name: bytes, data: bytes) -> bytes:
    return name + len(data).to_bytes(4, "little") + data + bytes(len(data) % 2)


def _riff(body: bytes) -> bytes:
    return b"RIFF" + (len(body) + 4).to_bytes(4, "little") + b"WEBP" + body


def _jpeg(image: Image.Image | None = None, orientation: int = 1, **options: object) -> bytes:
    options |= {"exif": _exif(orientation), "xmp": MARK, "comment": MARK, "icc_profile": ICC}
    content = _save(image or _picture(), "JPEG", quality=95, subsampling=0, **options)
    extra = _segment(0xED, b"Photoshop 3.0\0" + MARK) + _segment(0xEB, MARK)
    # The same codes as the blocks that stay, with other names in them.
    extra += _segment(0xE0, b"JFXX\0" + MARK) + _segment(0xE2, b"MPF\0" + MARK)
    return content[:2] + extra + content[2:] + MARK


def _png(image: Image.Image | None = None, orientation: int = 1, **options: object) -> bytes:
    text = PngImagePlugin.PngInfo()
    text.add_text("Comment", MARK.decode())
    text.add_itxt("XML:com.adobe.xmp", MARK.decode())
    text.add_text("Raw profile", MARK.decode() * 9, zip=True)
    options |= {"pnginfo": text, "exif": _exif(orientation), "icc_profile": ICC}
    content = _save(image or _picture(), "PNG", **options)
    extra = _png_chunk(b"tIME", MARK[:7]) + _png_chunk(b"zzZz", MARK)
    return content[:-12] + extra + content[-12:] + MARK


def _gif_start(content: bytes) -> int:
    return 13 + (3 << ((content[10] & 7) + 1) if content[10] & 0x80 else 0)


def _gif(image: Image.Image | None = None, **options: object) -> bytes:
    content = _save(image or _picture("P"), "GIF", comment=MARK, **options)
    start = _gif_start(content)
    xmp = b"\x21\xff\x0bXMP DataXMP\x0c" + MARK + b"\0"
    return (
        content[:start] + GIF_PROFILE + xmp + content[start:-1] + PLAIN_TEXT + content[-1:] + MARK
    )


def _webp(image: Image.Image | None = None, orientation: int = 1, **options: object) -> bytes:
    options = {"lossless": True, "exif": _exif(orientation), "xmp": MARK, **options}
    body = _save(image or _picture(), "WEBP", icc_profile=ICC, **options)[12:]
    frame = body.find(b"ANMF")
    if frame >= 0:  # an unknown chunk inside the first frame as well
        end = frame + 8 + int.from_bytes(body[frame + 4 : frame + 8], "little")
        data = body[frame + 8 : end] + _riff_chunk(b"ZZZZ", MARK)
        body = body[:frame] + _riff_chunk(b"ANMF", data) + body[end:]
    return _riff(body + _riff_chunk(b"ZZZZ", MARK)) + MARK


def _animation(build: Callable[..., bytes], mode: str, **options: object) -> bytes:
    first, *rest = [_picture(mode, turn) for turn in range(3)]
    options |= {"duration": [50, 120, 200], "loop": 3}
    return build(first, save_all=True, append_images=rest, **options)


def _mpo(orientation: int = 1) -> bytes:
    options = {"save_all": True, "append_images": [_picture(turn=1)], "comment": MARK}
    options |= {"quality": 95, "subsampling": 0}
    return _save(_picture(), "MPO", exif=_exif(orientation), **options)


def _with_jfif_thumbnail() -> bytes:
    content = _save(_picture(), "JPEG")
    jfif = content[6:18] + bytes((len(MARK) // 3, 1)) + MARK
    return content[:2] + _segment(0xE0, jfif) + content[20:]


# Every kind of file the upload takes, each with something beside the picture.
FILES: dict[str, tuple[str, Callable[[], bytes]]] = {
    "jpeg": (JPEG, _jpeg),
    "jpeg-progressive": (JPEG, lambda: _jpeg(progressive=True)),
    "jpeg-grey": (JPEG, lambda: _jpeg(_picture("L"))),
    "jpeg-cmyk": (JPEG, lambda: _jpeg(_picture("CMYK"))),
    "jpeg-restarts": (JPEG, lambda: _jpeg(restart_marker_blocks=1)),
    "jpeg-mpo": (JPEG, _mpo),
    "jpeg-thumbnail": (JPEG, _with_jfif_thumbnail),
    "png": (PNG, _png),
    "png-alpha": (PNG, lambda: _png(_picture("RGBA"))),
    "png-palette-trns": (PNG, lambda: _png(_see_through())),
    "png-rgb-trns": (PNG, lambda: _png(transparency=COLOURS[0])),
    "png-animated": (PNG, lambda: _animation(_png, "RGBA", disposal=1, orientation=6)),
    "gif": (GIF, _gif),
    "gif-transparent": (GIF, lambda: _gif(transparency=1)),
    "gif-animated": (GIF, lambda: _animation(_gif, "P", disposal=2)),
    "webp": (WEBP, _webp),
    "webp-lossy": (WEBP, lambda: _webp(lossless=False)),
    "webp-alpha": (WEBP, lambda: _webp(_picture("RGBA"), lossless=False)),
    "webp-animated": (WEBP, lambda: _animation(_webp, "RGBA", orientation=6)),
}


def _frames(content: bytes) -> list[tuple]:
    """What a viewer shows: size, pixels and timing of every frame."""
    with Image.open(BytesIO(content)) as image:
        count = 1 if image.format == "MPO" else getattr(image, "n_frames", 1)
        return [
            (
                frame.size,
                frame.convert("RGBA").tobytes(),
                [frame.info.get(key) for key in ("duration", "loop", "disposal", "blend")],
                getattr(frame, "disposal_method", None),
            )
            for frame in islice(ImageSequence.Iterator(image), count)
        ]


@pytest.mark.parametrize("name", FILES)
def test_only_the_picture_is_left(name):
    # GIVEN
    content_type, build = FILES[name]
    content = build()

    # WHEN
    result = normalise_image(content, content_type)

    # THEN
    hidden = [MARK, b"eXIf", b"tEXt", b"zTXt", b"iTXt", b"tIME", b"zzZz", b"ZZZZ", b"EXIF", b"XMP "]
    assert [block for block in hidden if block in result] == []
    with Image.open(BytesIO(result)) as image, Image.open(BytesIO(content)) as source:
        assert not {"exif", "xmp", "comment", "XML:com.adobe.xmp"} & set(image.info)
        assert dict(image.getexif()) == {}
        assert image.info.get("icc_profile") == source.info.get("icc_profile")
    assert (GIF_PROFILE in result) == (content_type == GIF)
    assert _frames(result) == _frames(content)
    assert normalise_image(result, content_type) == result


def _gif_with(position: str, extra: bytes) -> bytes:
    content = _save(_picture("P"), "GIF")
    at = _gif_start(content) if position == "before" else len(content) - 1
    return content[:at] + extra + content[at:]


class TestBlocks:
    def test_the_jfif_thumbnail_is_cut(self):
        result = normalise_image(_with_jfif_thumbnail(), JPEG)

        assert (result[2:6], result[18:20]) == (b"\xff\xe0\x00\x10", b"\0\0")

    def test_the_second_picture_of_an_mpo_file_goes(self):
        result = normalise_image(_mpo(), JPEG)

        assert result.count(b"\xff\xd8\xff") == 1

    def test_a_webp_header_stops_announcing_metadata(self):
        content = _webp()
        assert content[20] & 0x0C == 0x0C  # the EXIF and XMP bits of VP8X

        assert normalise_image(content, WEBP)[20] == content[20] & ~0x0C

    @pytest.mark.parametrize(
        "extra", [b"\xff\xff\xff" + _segment(0xEC, MARK), b"\xff\x00"], ids=["fill", "stray"]
    )
    def test_a_jpeg_loses_fill_and_gets_its_end_marker(self, extra):
        complete = normalise_image(_jpeg(), JPEG)

        assert normalise_image(complete[:2] + extra + complete[2:-2], JPEG) == complete

    @pytest.mark.parametrize(
        "content",
        [
            _gif_with("before", PLAIN_TEXT),
            _gif_with("after", b"\0" + MARK),
            _save(_picture("P"), "GIF")[:-1],
        ],
        ids=["dropped-text", "unknown-block", "no-trailer"],
    )
    def test_a_gif_ends_with_its_last_whole_picture(self, content):
        assert normalise_image(content, GIF) == _save(_picture("P"), "GIF")


class TestOrientation:
    @pytest.mark.parametrize(
        "content",
        [_jpeg(orientation=orientation) for orientation in range(2, 9)] + [_mpo(6)],
        ids=[*map(str, range(2, 9)), "mpo"],
    )
    def test_a_jpeg_is_turned_as_its_tag_says(self, content):
        # GIVEN
        with Image.open(BytesIO(content)) as source:
            expected = ImageOps.exif_transpose(source).convert("RGB")

        # WHEN
        result = normalise_image(content, JPEG)

        # THEN
        assert MARK not in result
        with Image.open(BytesIO(result)) as image:
            assert (image.format, image.size) == ("JPEG", expected.size)
            assert dict(image.getexif()) == {}
            assert max(ImageStat.Stat(ImageChops.difference(image, expected)).mean) < 3
        assert normalise_image(result, JPEG) == result

    def test_a_turned_png_keeps_what_describes_its_colours(self):
        """The chunks that tell a viewer how to show the pixels follow them."""
        chunks = _png_chunk(b"gAMA", (45455).to_bytes(4)) + _png_chunk(b"cICP", b"\x0c\x0d\0\x01")
        content = _save(_picture(), "PNG", exif=_exif(6))
        content = content[:33] + chunks + content[33:]

        result = normalise_image(content, PNG)

        assert result[33 : 33 + len(chunks)] == chunks
        with Image.open(BytesIO(result)) as image:
            assert image.size == (16, 32)
            image.load()

    def test_one_photo_is_decoded_at_a_time(self, monkeypatch):
        """Each takes hundreds of megabytes, so the second waits for the first."""
        # GIVEN a turn that reports how many run beside it
        turn = ImageOps.exif_transpose
        running, together = [], []

        def slow_turn(image: Image.Image) -> Image.Image | None:
            running.append(1)
            together.append(len(running))
            time.sleep(0.05)
            running.pop()
            return turn(image)

        monkeypatch.setattr(ImageOps, "exif_transpose", slow_turn)
        content = _save(_picture(), "JPEG", exif=_exif(6))

        # WHEN
        with ThreadPoolExecutor(max_workers=3) as pool:
            list(pool.map(normalise_image, [content] * 3, [JPEG] * 3))

        # THEN
        assert together == [1, 1, 1]

    @pytest.mark.parametrize("step", [(Image, "open"), (ImageOps, "exif_transpose")])
    def test_running_out_of_memory_is_not_a_damaged_file(self, monkeypatch, step):
        content = _save(_picture(), "JPEG", exif=_exif(6))
        monkeypatch.setattr(*step, MagicMock(side_effect=MemoryError))

        with pytest.raises(MemoryError):
            normalise_image(content, JPEG)

    @pytest.mark.parametrize(
        ("mode", "options"),
        [("L", {}), ("CMYK", {}), ("RGB", {"progressive": True}), ("RGB", {"subsampling": 2})],
    )
    def test_a_turned_jpeg_keeps_its_mode_and_tables(self, mode, options):
        picture = _picture(mode).resize((128, 64), Image.Resampling.NEAREST)
        content = _save(picture, "JPEG", exif=_exif(3), icc_profile=ICC, **options)

        result = normalise_image(content, JPEG)

        with Image.open(BytesIO(content)) as source, Image.open(BytesIO(result)) as image:
            assert (image.mode, image.info["icc_profile"]) == (mode, ICC)
            assert image.quantization == source.quantization
            assert JpegImagePlugin.get_sampling(image) == JpegImagePlugin.get_sampling(source)
            expected = source.transpose(Image.Transpose.ROTATE_180).convert("RGB")
            difference = ImageChops.difference(image.convert("RGB"), expected)
            assert max(ImageStat.Stat(difference).mean) < 3

    @pytest.mark.parametrize(
        ("content_type", "content", "tolerance"),
        [
            (PNG, _png(orientation=6), 0),
            (PNG, _png(_picture("RGBA"), orientation=6), 0),
            (PNG, _png(_see_through(), orientation=6), 0),
            (PNG, _png(orientation=6, transparency=COLOURS[0]), 0),
            (WEBP, _webp(orientation=6), 0),
            (WEBP, _webp(_picture("RGBA"), orientation=6), 0),
            (WEBP, _webp(orientation=6, lossless=False), 12),
        ],
        ids=["png", "png-alpha", "png-palette", "png-trns", "webp", "webp-alpha", "webp-lossy"],
    )
    def test_png_and_webp_are_turned_in_their_own_form(self, content_type, content, tolerance):
        with Image.open(BytesIO(content)) as source:
            mode = source.mode
            expected = ImageOps.exif_transpose(source).convert("RGBA")

        result = normalise_image(content, content_type)

        assert MARK not in result
        assert (b"VP8L" in result) == (b"VP8L" in content)
        with Image.open(BytesIO(result)) as image:
            assert (image.size, image.mode, image.info["icc_profile"]) == ((16, 32), mode, ICC)
            difference = ImageChops.difference(image.convert("RGBA"), expected)
            assert max(ImageStat.Stat(difference).mean) <= tolerance


class TestUnreadable:
    @pytest.mark.parametrize(
        ("content_type", "content"),
        [
            (JPEG, b""),
            (JPEG, _save(_picture(), "PNG")),
            (JPEG, b"\xff\xd8\xff\xd9"),
            (JPEG, _save(_picture(), "JPEG")[:20] + b"\xff\xdb\xff\xff\0"),
            (PNG, _save(_picture(), "PNG")[:-20]),
            (PNG, _save(_picture(), "PNG")[:33]),
            (PNG, _save(_picture(), "PNG")[:33] + b"\xff\xff\xff\xffIDAT"),
            (GIF, _save(_picture("P"), "GIF")[:-8]),
            (GIF, _save(_picture("P"), "GIF")[:13]),
            (WEBP, _save(_picture(), "WEBP")[:-4]),
            (WEBP, _riff(b"VP8 \xff\xff\0\0")),
            (WEBP, _riff(_riff_chunk(b"ANMF", bytes(8)))),
            (WEBP, _riff(_riff_chunk(b"ICCP", ICC))),
            ("application/octet-stream", _save(_picture(), "JPEG")),
        ],
    )
    def test_a_broken_structure_is_refused(self, content_type, content):
        with pytest.raises(UnreadableImageError):
            normalise_image(content, content_type)

    @pytest.mark.parametrize("orientation", [1, 6])
    @pytest.mark.parametrize("second_header", [0xDE, 0xC0])
    def test_the_size_that_is_decoded_is_the_size_that_is_checked(self, orientation, second_header):
        """A second header with a small size does not hide the size of the picture."""
        # GIVEN a frame header over the pixel budget, followed by a small one
        content = _save(_picture(), "JPEG", exif=_exif(orientation))
        start = content.index(b"\xff\xc0")
        header = content[start : start + 2 + int.from_bytes(content[start + 2 : start + 4])]
        large = header[:5] + (30000).to_bytes(2) * 2 + header[9:]
        small = bytes((0xFF, second_header)) + header[2:]
        content = content.replace(header, large + small)
        assert validate_image_dimensions(content)

        # WHEN/THEN
        with pytest.raises(UnreadableImageError):
            normalise_image(content, JPEG)

    @pytest.mark.parametrize("orientation", [1, 6])
    def test_a_jpeg_has_a_limited_number_of_scans(self, orientation):
        """Every scan decodes the whole canvas again, so their number bounds the time."""
        # GIVEN a progressive file and its last scan
        content = _save(_picture(), "JPEG", progressive=True, exif=_exif(orientation))
        last_scan = content[content.rindex(b"\xff\xda") : -2]
        missing = 100 - content.count(b"\xff\xda")

        # WHEN/THEN
        normalise_image(content[:-2] + last_scan * missing + b"\xff\xd9", JPEG)
        with pytest.raises(UnreadableImageError, match="too many scans"):
            normalise_image(content[:-2] + last_scan * (missing + 1) + b"\xff\xd9", JPEG)

    @pytest.mark.parametrize(
        ("content_type", "content"),
        [
            (JPEG, _jpeg()),
            (JPEG, _jpeg(orientation=6)),
            (PNG, _png()),
            (GIF, _gif()),
            (WEBP, _animation(_webp, "RGBA")),
        ],
        ids=["jpeg", "jpeg-turned", "png", "gif", "webp-animated"],
    )
    def test_no_damage_raises_anything_else(self, content_type, content):
        # GIVEN the file cut at every byte, and with every byte overwritten
        damaged = [content[:end] for end in range(len(content))]
        for index in range(len(content)):
            damaged += [content[:index] + byte + content[index + 1 :] for byte in (b"\0", b"\xff")]

        # WHEN
        refused = 0
        for file in damaged:
            try:
                normalise_image(file, content_type)
            except UnreadableImageError:
                refused += 1

        # THEN
        assert refused > 0
