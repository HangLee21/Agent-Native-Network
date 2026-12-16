"""RNE1 receive evidence, Python 3.4 compatible. Not a LoRaWAN payload."""
import binascii
import struct

KINDS = {1: 'started', 2: 'received', 3: 'complete', 4: 'failed'}

def decode_event(raw):
    if len(raw) < 60 or raw[:4] != b'RNE1' or raw[4] != 1 or raw[5] not in KINDS or raw[7] != 8:
        raise ValueError('invalid RNE1 header')
    kind, step, length = raw[5], raw[6], raw[44]
    if not 1 <= length <= 64 or len(raw) != 60 + length or raw[45:48] != b'\x00'*3:
        raise ValueError('invalid RNE1 size')
    if (binascii.crc32(raw[:-4]) & 0xffffffff) != struct.unpack('<I', raw[-4:])[0]:
        raise ValueError('invalid RNE1 CRC')
    if step > 8 or (kind == 1 and step != 0) or (kind == 2 and not 1 <= step <= 7) or (kind == 3 and step != 8) or (kind == 4 and not 1 <= step <= 8):
        raise ValueError('invalid RNE1 step')
    def mac(offset):
        value = raw[offset:offset+6]
        if value[0] & 1 or value == b'\x00'*6: raise ValueError('invalid MAC')
        return ':'.join('%02x' % x for x in value)
    reporter, root, origin, target = mac(8), mac(18), mac(32), mac(38)
    reporter_boot, root_boot, run = struct.unpack_from('<I', raw, 14)[0], struct.unpack_from('<I', raw, 24)[0], struct.unpack_from('<I', raw, 28)[0]
    if not reporter_boot or not root_boot or not run: raise ValueError('invalid run identity')
    if kind in (2, 3) and reporter != target: raise ValueError('receipt reporter mismatch')
    if kind in (1, 3) and reporter != root: raise ValueError('root mismatch')
    if reporter == root and reporter_boot != root_boot: raise ValueError('root boot mismatch')
    return dict(schema='ring.event.v1', kind=KINDS[kind], step=step, reporter_id=reporter,
                reporter_boot=reporter_boot, root_id=root, root_boot=root_boot, run_id=run,
                from_id=origin, to_id=target, payload_hex=binascii.hexlify(raw[56:-4]).decode('ascii'),
                observed_at_ms=struct.unpack_from('<Q', raw, 48)[0])
