"""Normalise a photo before it is stored: pixels, colour profile and animation, nothing else.

A JPEG, PNG, GIF or WebP file is rewritten block by block without decoding, and only the blocks
named here are copied, transparency included. A still photo that its EXIF orientation tag turns
is first decoded, turned and encoded again.
"""

import re
import threading
from collections.abc import Callable, Iterator
from contextlib import suppress
from io import BytesIO
from typing import Any, Final

from PIL import ExifTags, Image, ImageOps, JpegImagePlugin

from api.services.storage.validation import validate_image_dimensions

# A marker is FF and a code: earlier FF bytes are fill, and FF 00 is data.
_JPEG_MARKER: Final = re.compile(rb"\xff[^\x00\xff]")
# Inside a scan the restart markers D0-D7 belong to the data too.
_JPEG_SCAN_END: Final = re.compile(rb"\xff[^\x00\xd0-\xd7\xff]")
_JPEG_SOS: Final = 0xDA
# TEM, the restart markers and a second SOI have no length and no data behind them.
_JPEG_BARE_MARKERS: Final = frozenset({0x01, *range(0xD0, 0xD9)})
# A progressive file has about 10 scans. Each one goes over the whole canvas again, so 5 MB of
# tiny scans would decode for minutes; 100 of them take about 1 s at the pixel limit.
_JPEG_MAX_SCANS: Final = 100
_JPEG_SOF: Final = frozenset(range(0xC0, 0xD0)) - {0xC4, 0xC8, 0xCC}
# Frame headers, DHT, DAC, DQT, DNL, DRI and SOS.
_JPEG_KEPT: Final = _JPEG_SOF | {0xC4, 0xCC, 0xDB, 0xDC, 0xDD, _JPEG_SOS}
# APP segments kept when their payload starts with the name.
_JPEG_KEPT_APPS: Final = {0xE0: b"JFIF\0", 0xE2: b"ICC_PROFILE\0", 0xEE: b"Adobe"}
_PNG_SIGNATURE: Final = b"\x89PNG\r\n\x1a\n"
_PNG_KEPT: Final = frozenset(
    {b"IHDR", b"PLTE", b"IDAT", b"tRNS", b"cHRM", b"gAMA", b"iCCP", b"sBIT", b"sRGB"}
    | {b"cICP", b"mDCV", b"cLLI", b"bKGD", b"pHYs", b"acTL", b"fcTL", b"fdAT"}
)
# What tells a viewer how to show the pixels, beside the colour profile.
_PNG_COLOUR: Final = frozenset({b"cHRM", b"gAMA", b"sRGB", b"cICP", b"mDCV", b"cLLI"})
_PNG_END: Final = b"\0\0\0\0IEND\xaeB`\x82"
_GIF_IMAGE, _GIF_EXTENSION, _GIF_TRAILER = 0x2C, 0x21, 0x3B
_GIF_CONTROL, _GIF_PLAIN_TEXT, _GIF_APPLICATION = 0xF9, 0x01, 0xFF
_GIF_LOOPING_APPS: Final = frozenset({b"NETSCAPE2.0", b"ANIMEXTS1.0"})
_GIF_PROFILE_APP: Final = b"ICCRGBG1012"
_WEBP_KEPT: Final = frozenset({b"VP8X", b"ICCP", b"ANIM", b"ANMF", b"ALPH", b"VP8 ", b"VP8L"})
_WEBP_KEPT_IN_FRAME: Final = frozenset({b"ALPH", b"VP8 ", b"VP8L"})
_WEBP_PICTURES: Final = frozenset({b"ANMF", b"VP8 ", b"VP8L"})
_WEBP_METADATA_FLAGS: Final = 0x08 | 0x04  # the EXIF and XMP bits of VP8X

_DECODE_LOCK: Final = threading.Lock()


class UnreadableImageError(ValueError):
    """Raised when the structure of an image file cannot be walked."""


def normalise_image(content: bytes, content_type: str) -> bytes:
    """Return the file with its picture alone, turned the way its orientation tag says.

    Normalising the result again gives the same bytes.

    :param content: Raw file bytes.
    :param content_type: MIME type of the file: JPEG, PNG, GIF or WebP.
    :return: The normalised file.
    :raises UnreadableImageError: If the file cannot be walked, is over the pixel budget once
        rewritten, or cannot be decoded to turn it.
    """
    rewrite = _REWRITES.get(content_type)
    if rewrite is None:
        raise UnreadableImageError("No rewrite for this content type")
    orientation = _orientation_to_apply(content, content_type)
    content = rewrite(content)
    # A block that goes can have been the one that named the size the caller checked.
    if not validate_image_dimensions(content):
        raise UnreadableImageError("The rewritten image has no size within the limit")
    if orientation != 1:
        content = rewrite(_turn(content, orientation))
    return content


def _orientation_to_apply(content: bytes, content_type: str) -> int:
    """Say which EXIF orientation the pixels have to be turned by, from the header alone.

    :param content: Raw file bytes.
    :param content_type: MIME type of the file.
    :return: The tag, 2 to 8, of a still photo that carries one, else 1: an animation keeps
        its stored orientation.
    :raises UnreadableImageError: If the header cannot be parsed.
    """
    if content_type == "image/gif":
        return 1
    try:
        with Image.open(BytesIO(content)) as image:
            # An MPO file counts two pictures and is a still JPEG all the same.
            if content_type != "image/jpeg" and getattr(image, "is_animated", False):
                return 1
            raw = image.info.get("exif", b"")
    except MemoryError:
        raise
    except Exception as error:  # Pillow raises many unrelated types on a damaged file
        raise UnreadableImageError("The image header cannot be parsed") from error
    orientation: int = 1
    with suppress(Exception):  # an EXIF block that cannot be parsed turns nothing
        exif = Image.Exif()
        exif.load(raw)
        orientation = exif.get(ExifTags.Base.Orientation, 1)
    return orientation if orientation in range(2, 9) else 1


def _turn(content: bytes, orientation: int) -> bytes:
    """Decode a rewritten still photo, turn its pixels and encode it in its own format."""
    output = BytesIO()
    try:
        # One photo at the pixel limit takes up to 500 MB at its peak, so they take turns.
        with _DECODE_LOCK, Image.open(BytesIO(content)) as image:
            options: dict[str, Any] = {"icc_profile": image.info.get("icc_profile")}
            if isinstance(image, JpegImagePlugin.JpegImageFile):
                tables = image.quantization
                options["qtables"] = [tables[number] for number in sorted(tables)]
                options["subsampling"] = JpegImagePlugin.get_sampling(image)
            elif image.format == "WEBP":
                lossless = any(name == b"VP8L" for name, _ in _riff_chunks(content, 12))
                # For a lossless file the quality is the effort: 20 takes 1.7 s, 80 4.5 s.
                quality = 20 if lossless else 90
                options |= {"quality": quality, "method": 4, "lossless": lossless, "exact": True}
            image.load()
            image.getexif()[ExifTags.Base.Orientation] = orientation
            upright = ImageOps.exif_transpose(image)
            upright.info = {k: v for k, v in upright.info.items() if k == "transparency"}
            upright.save(output, format=image.format, **options)
    except MemoryError:
        raise
    except Exception as error:  # as above
        raise UnreadableImageError("The image cannot be decoded") from error
    turned = output.getvalue()
    if turned.startswith(_PNG_SIGNATURE):
        colour = b"".join(chunk for name, chunk in _png_chunks(content) if name in _PNG_COLOUR)
        header_end = len(_PNG_SIGNATURE) + 25
        turned = turned[:header_end] + colour + turned[header_end:]
    return turned


def _jpeg_segments(content: bytes) -> Iterator[tuple[int, int, int]]:
    """Yield the code, start and end of each segment up to the end marker, scans with their data."""
    position = 2
    scans = 0
    while marker := _JPEG_MARKER.search(content, position):
        code = content[marker.start() + 1]
        position = marker.end()
        if code == 0xD9:
            return
        if code in _JPEG_BARE_MARKERS:
            continue
        end = position + int.from_bytes(content[position : position + 2])
        if not position + 2 <= end <= len(content):
            raise UnreadableImageError("A JPEG segment runs past the file")
        if code == _JPEG_SOS:
            scans += 1
            if scans > _JPEG_MAX_SCANS:
                raise UnreadableImageError("A JPEG file with too many scans")
            scan_end = _JPEG_SCAN_END.search(content, end)
            end = scan_end.start() if scan_end else len(content)
        yield code, marker.start(), end
        position = end


def _jpeg_app(code: int, payload: bytes) -> bytes:
    """Return an APP segment without what is not part of the picture, or nothing."""
    name = _JPEG_KEPT_APPS.get(code)
    if name is None or not payload.startswith(name):
        return b""
    if code == 0xE0:  # JFIF without its thumbnail
        payload = payload[:12].ljust(12, b"\0") + b"\0\0"
    elif code == 0xEE:  # Adobe at its own size
        payload = payload[:12]
    return bytes((0xFF, code)) + (len(payload) + 2).to_bytes(2) + payload


def _jpeg(content: bytes) -> bytes:
    """Copy the segments of the first picture up to its end marker."""
    if not content.startswith(b"\xff\xd8"):
        raise UnreadableImageError("Not a JPEG file")
    output = bytearray(b"\xff\xd8")
    kept: list[int] = []
    for code, start, end in _jpeg_segments(content):
        if code in _JPEG_KEPT:
            output += content[start:end]
            kept.append(code)
        else:
            output += _jpeg_app(code, content[start + 4 : end])
    if _JPEG_SOS not in kept or sum(code in _JPEG_SOF for code in kept) != 1:
        raise UnreadableImageError("A JPEG file without one picture")
    return bytes(output + b"\xff\xd9")


def _png_chunks(content: bytes) -> Iterator[tuple[bytes, bytes]]:
    """Yield the name of each chunk before the end chunk, and the whole chunk."""
    position = len(_PNG_SIGNATURE)
    while position < len(content):
        end = position + 12 + int.from_bytes(content[position : position + 4])
        if end > len(content):
            raise UnreadableImageError("A PNG chunk runs past the file")
        name = content[position + 4 : position + 8]
        if name == b"IEND":
            return
        yield name, content[position:end]
        position = end


def _png(content: bytes) -> bytes:
    """Copy the chunks up to the end chunk."""
    if not content.startswith(_PNG_SIGNATURE) or content[12:16] != b"IHDR":
        raise UnreadableImageError("Not a PNG file")
    output = bytearray(_PNG_SIGNATURE)
    pixels = False
    for name, chunk in _png_chunks(content):
        if name in _PNG_KEPT:
            output += chunk
            pixels = pixels or name == b"IDAT"
    if not pixels:
        raise UnreadableImageError("A PNG file without a picture")
    return bytes(output + _PNG_END)


def _gif(content: bytes) -> bytes:
    """Copy the images with their control blocks, the colour profile and the loop count."""
    if content[:6] not in (b"GIF87a", b"GIF89a") or len(content) < 13:
        raise UnreadableImageError("Not a GIF file")
    position = 13 + _gif_colour_table(content[10])
    if position > len(content):
        raise UnreadableImageError("A GIF colour table runs past the file")
    output = bytearray(content[:position])
    control = b""
    images = 0
    for label, start, end in _gif_blocks(content, position):
        if label is None:
            output += control + content[start:end]
            control = b""
            images += 1
        elif label == _GIF_CONTROL and content[start + 2] == 4:
            control = content[start : start + 7] + b"\0"
        elif label == _GIF_PLAIN_TEXT:
            control = b""  # it belonged to the text that goes
        elif label == _GIF_APPLICATION:
            output += _gif_application(content[start + 2 : end])
    if not images:
        raise UnreadableImageError("A GIF file without a picture")
    return bytes(output) + bytes((_GIF_TRAILER,))


def _gif_blocks(content: bytes, position: int) -> Iterator[tuple[int | None, int, int]]:
    """Yield the label of each extension, None for an image, with the start and end of the block.

    The walk ends at the trailer, or at data that is no whole block, where viewers end too.
    """
    while position < len(content):
        start, introducer = position, content[position]
        label = None
        if introducer == _GIF_IMAGE and start + 10 <= len(content):
            # The descriptor, the local colour table and the LZW code size, then the data.
            position = start + 11 + _gif_colour_table(content[start + 9])
        elif introducer == _GIF_EXTENSION and start + 2 <= len(content):
            label = content[start + 1]
            position = start + 2
        else:
            return
        position = _gif_sub_blocks(content, position)
        yield label, start, position


def _gif_colour_table(flags: int) -> int:
    """Return the size of the colour table that a packed flags byte announces."""
    return 3 << ((flags & 7) + 1) if flags & 0x80 else 0


def _gif_sub_blocks(content: bytes, position: int) -> int:
    """Return the position after the sub-blocks at ``position`` and their terminator."""
    try:
        while size := content[position]:
            position += size + 1
    except IndexError:
        raise UnreadableImageError("GIF data ends inside a block") from None
    return position + 1


def _gif_application(blocks: bytes) -> bytes:
    """Return the application extension of these sub-blocks: a colour profile or a loop count."""
    if blocks[0] != 11:
        return b""
    if blocks[1:12] == _GIF_PROFILE_APP:
        return b"\x21\xff" + blocks
    if blocks[1:12] not in _GIF_LOOPING_APPS:
        return b""
    position = 12
    while size := blocks[position]:
        if size == 3 and blocks[position + 1] == 1:
            return b"\x21\xff" + blocks[:12] + blocks[position : position + 4] + b"\0"
        position += size + 1
    return b""


def _riff_chunks(content: bytes, position: int) -> Iterator[tuple[bytes, bytes]]:
    """Yield the name and data of each chunk from ``position`` to the end."""
    while position < len(content):
        end = position + 8 + int.from_bytes(content[position + 4 : position + 8], "little")
        if end > len(content):
            raise UnreadableImageError("A WebP chunk runs past the file")
        yield content[position : position + 4], content[position + 8 : end]
        position = end + (end - position) % 2


def _riff_chunk(name: bytes, data: bytes) -> bytes:
    """Write a chunk, padded to an even length."""
    return name + len(data).to_bytes(4, "little") + data + bytes(len(data) % 2)


def _webp(content: bytes) -> bytes:
    """Copy the chunks inside the RIFF size and write the size anew."""
    end = 8 + int.from_bytes(content[4:8], "little")
    if content[:4] != b"RIFF" or content[8:12] != b"WEBP" or end > len(content):
        raise UnreadableImageError("Not a WebP file")
    output = bytearray(b"WEBP")
    pictures = False
    for name, data in _riff_chunks(content[:end], 12):
        if name not in _WEBP_KEPT:
            continue
        if (name == b"VP8X" and len(data) < 10) or (name == b"ANMF" and len(data) < 16):
            raise UnreadableImageError("A short WebP chunk")
        if name == b"VP8X":
            data = bytes((data[0] & ~_WEBP_METADATA_FLAGS,)) + data[1:10]
        elif name == b"ANMF":
            inner = _riff_chunks(data, 16)
            data = data[:16] + b"".join(
                _riff_chunk(*part) for part in inner if part[0] in _WEBP_KEPT_IN_FRAME
            )
        output += _riff_chunk(name, data)
        pictures = pictures or name in _WEBP_PICTURES
    if not pictures:
        raise UnreadableImageError("A WebP file without a picture")
    return b"RIFF" + len(output).to_bytes(4, "little") + bytes(output)


_REWRITES: Final[dict[str, Callable[[bytes], bytes]]] = {
    "image/jpeg": _jpeg,
    "image/png": _png,
    "image/gif": _gif,
    "image/webp": _webp,
}
