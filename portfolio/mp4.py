"""
Reads size, codec, length and frame rate from an MP4 or MOV file's index
(its "moov" box) without decoding or changing the film.
"""
import os
from struct import error as StructError, unpack_from

from .errors import UserError

# Codecs that current browsers can play. ProRes, DNxHD and similar cannot.
PLAYABLE = {b'avc1', b'avc3', b'hvc1', b'hev1', b'av01', b'vp09'}
FIRST_BOXES = {b'ftyp', b'wide', b'free', b'skip', b'mdat', b'moov'}
LARGEST_INDEX = 128 * 1024 * 1024
DAMAGED = 'This film file is damaged or incomplete.'


def read_file(path):
    end = os.path.getsize(path)
    with open(path, 'rb') as file:
        at = 0
        while at + 8 <= end:
            file.seek(at)
            head = file.read(16)
            size, kind, header = unpack_from('>I', head)[0], head[4:8], 8
            if size == 1 and len(head) == 16:
                size, header = unpack_from('>Q', head, 8)[0], 16
            elif size == 0:
                size = end - at
            if (at == 0 and kind not in FIRST_BOXES) or size < header:
                break
            if kind == b'moov':
                if size > LARGEST_INDEX or at + size > end:
                    break
                file.seek(at + header)
                return read_index(file.read(size - header))
            at += size
    raise UserError('This file is not a complete MP4 or MOV film.')


def read_index(moov):
    """Takes the contents of the moov box, without its header."""
    try:
        for kind, trak in boxes(moov):
            if kind == b'trak' and find(trak, b'mdia', b'hdlr')[8:12] == b'vide':
                return read_track(trak)
    except (StructError, IndexError):
        raise UserError(DAMAGED)
    raise UserError('No video track was found in this file.')


def read_track(trak):
    entry = find(trak, b'mdia', b'minf', b'stbl', b'stsd')
    codec = entry[12:16]
    width, height = unpack_from('>HH', entry, 40)

    # Phones store vertical films sideways with a rotation matrix.
    tkhd = find(trak, b'tkhd')
    a, b = unpack_from('>II', tkhd, 52 if tkhd[0] == 1 else 40)
    if a == 0 and b != 0:
        width, height = height, width

    mdhd = find(trak, b'mdia', b'mdhd')
    scale, length = unpack_from('>IQ', mdhd, 20) if mdhd[0] == 1 else unpack_from('>II', mdhd, 12)
    duration = length / scale if scale else 0

    stts = find(trak, b'mdia', b'minf', b'stbl', b'stts')
    runs = unpack_from('>I', stts, 4)[0]
    samples = sum(unpack_from('>I', stts, at)[0] for at in range(8, min(8 + runs * 8, len(stts) - 7), 8))

    return {
        'width': width,
        'height': height,
        'duration': round(duration, 3),
        'fps': round(samples / duration, 3) if duration else 0,
        'playable': codec in PLAYABLE,
        'codec': codec_string(codec.decode('latin-1'), entry[94:]),
    }


def codec_string(codec, config):
    """The codec name in the form browsers expect, so they can say whether they can play it."""
    for kind, body in boxes(config):
        if kind == b'avcC':
            return f'{codec}.{body[1:4].hex()}'
        if kind == b'hvcC':
            profile = body[1]
            compatibility = int(f'{unpack_from(">I", body, 2)[0]:032b}'[::-1], 2)
            limits = ''.join(f'.{byte:02X}' if byte else '.' for byte in body[6:12]).rstrip('.')
            space = ('', 'A', 'B', 'C')[profile >> 6]
            tier = 'H' if profile & 32 else 'L'
            return f'{codec}.{space}{profile & 31}.{compatibility:X}.{tier}{body[12]}{limits}'
        if kind == b'av1C':
            level, flags = body[1], body[2]
            depth = (12 if flags & 0x20 else 10) if flags & 0x40 else 8
            return f'av01.{level >> 5}.{level & 31:02d}{"H" if flags & 0x80 else "M"}.{depth:02d}'
        if kind == b'vpcC':
            return f'vp09.{body[4]:02d}.{body[5]:02d}.{body[6] >> 4:02d}'
    return codec.strip()


def find(data, *path):
    for wanted in path:
        data = next((body for kind, body in boxes(data) if kind == wanted), None)
        if data is None:
            raise UserError(DAMAGED)
    return data


def boxes(data):
    at = 0
    while at + 8 <= len(data):
        size = unpack_from('>I', data, at)[0]
        if size < 8 or at + size > len(data):
            return
        yield data[at + 4:at + 8], data[at + 8:at + size]
        at += size
