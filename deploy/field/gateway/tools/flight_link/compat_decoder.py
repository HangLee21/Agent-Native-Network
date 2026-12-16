"""LRN1 decoder for the RHF gateway's Python 3.4 runtime."""
import struct
import zlib

HEADER = struct.Struct('<4sBBBB6sIIQIBBII')
ROW = struct.Struct('<6sIBBHHbHB')
MAX_ROWS = 8
MAX_FRAME = 208


def _mac(raw):
    if len(raw) != 6 or raw[0] & 1 or not any(raw):
        raise ValueError('unicast nonzero MAC required')
    return ':'.join('{:02x}'.format(b) for b in raw)


def decode_frame(data):
    if not isinstance(data, bytes) or not 48 <= len(data) <= MAX_FRAME:
        raise ValueError('LRN1 frame length')
    magic, hlen, rlen, flags, count, mac, boot, seq, stamp, group, total, number, period, delay = HEADER.unpack_from(data)
    if magic != b'LRN1' or hlen != 44 or rlen != 20 or flags & ~31:
        raise ValueError('LRN1 header/version')
    if not boot or not seq or not group or not 1000 <= period <= 3600000:
        raise ValueError('LRN1 identity/period')
    legacy_truncated = number == 0 and count == MAX_ROWS and total > count and not flags & 1
    if count > MAX_ROWS or not count <= total <= 32 or (bool(flags & 1) != (count < total) and not legacy_truncated):
        raise ValueError('LRN1 row/truncation declaration')
    has_status, has_gps = bool(flags & 8), bool(flags & 16)
    if len(data) != 48 + ROW.size * count + (24 if has_status else 0) + (20 if has_gps else 0):
        raise ValueError('LRN1 exact frame length')
    if struct.unpack_from('<I', data, len(data) - 4)[0] != zlib.crc32(data[:-4]):
        raise ValueError('LRN1 CRC32')
    if not flags & 4 and delay:
        raise ValueError('invalid TX delay encoding')
    observer = _mac(mac)
    rows, peers = [], set()
    for i in range(count):
        off = 44 + i * ROW.size
        peer, epoch, state, valid, seen, ack, rssi, age, channel = ROW.unpack_from(data, off)
        peer_id = _mac(peer)
        if peer_id == observer or peer_id in peers or not epoch or state > 2 or valid & ~15:
            raise ValueError('LRN1 peer/state/flags')
        if seen > 12000 or ack > 9000:
            raise ValueError('LRN1 age bounds')
        if (not valid & 1 and ack) or (not valid & 2 and rssi) or (not valid & 8 and channel):
            raise ValueError('noncanonical missing field')
        if (state == 2 and not valid & 1) or (valid & 8 and (not valid & 4 or not 1 <= channel <= 14)):
            raise ValueError('inconsistent validity flags')
        row = dict(peer_id=peer_id, peer_boot=epoch, state=('lost', 'heard', 'bidirectional')[state],
                   valid=valid, seen_age_ms=seen, ack_age_ms=ack if valid & 1 else None,
                   rssi_dbm=rssi if valid & 2 else None, wifi_rssi_dbm=rssi if valid & 2 else None,
                   channel=channel if valid & 8 else None, wifi_channel=channel if valid & 8 else None,
                   rf_source='measured' if valid & 2 else 'unavailable')
        if number:
            # New firmware reuses the high byte of RF age for source. The full age
            # is no longer recoverable; never invent one from the truncated byte.
            source = data[off + 18]
            row['link_source'] = ('espnow', 'wifi_host', 'lora24')[source] if source < 3 else 'unknown'
            row['rf_age_ms'] = None
        else:
            if age > 12000 or (not valid & 4 and age) or (valid & 2 and not valid & 4):
                raise ValueError('legacy RF age/validity')
            row['rf_age_ms'] = age if valid & 4 else None
        peers.add(peer_id)
        rows.append(row)
    status = gps = None
    offset = 44 + ROW.size * count
    if has_status:
        b = offset
        status = dict(reset_reason=data[b], supply_mv=struct.unpack_from('<H', data, b+1)[0],
                      die_temp_c=struct.unpack_from('<b', data, b+3)[0], heap_free_kb=data[b+4],
                      queue_depth=data[b+5], tx_drops=data[b+6], routes=data[b+7],
                      lora_tx_power_dbm=struct.unpack_from('<b', data, b+8)[0], lora_sf=data[b+9],
                      fault_flags=data[b+10], pi_flags=data[b+11], pi_cpu_temp_c=struct.unpack_from('<b', data, b+12)[0],
                      pi_load_x10=data[b+13], pi_mem_free_mb=struct.unpack_from('<H', data, b+14)[0],
                      pi_wifi_rssi=struct.unpack_from('<b', data, b+16)[0], serial_errors=data[b+17],
                      battery_pct=data[b+18], wifi_channel=data[b+19] or None)
        offset += 24
    if has_gps:
        b = offset
        gflags = data[b]
        gps = dict(flags=gflags, valid=bool(gflags & 1), fix_3d=bool(gflags & 2),
                   lat_e7=struct.unpack_from('<i', data, b+1)[0], lon_e7=struct.unpack_from('<i', data, b+5)[0],
                   alt_m=struct.unpack_from('<h', data, b+9)[0], speed_cms=struct.unpack_from('<H', data, b+11)[0],
                   heading_cdeg=struct.unpack_from('<H', data, b+13)[0], sats=data[b+15],
                   hdop_x10=data[b+16], vdop_x10=data[b+17])
        if data[b+18] & 128:
            pct = data[b+18] & 127
            if data[b+19] >= 50 or (pct > 100 and pct != 127) or gflags not in (0,3,7):
                raise ValueError('invalid fc telemetry')
            if gps['valid'] and (abs(gps['lat_e7'])>900000000 or abs(gps['lon_e7'])>1800000000 or
                                 (gps['lat_e7']==0 and gps['lon_e7']==0)):
                raise ValueError('invalid fc position')
            if not gps['valid']:
                for k in ('lat_e7','lon_e7','alt_m','speed_cms','heading_cdeg','hdop_x10','vdop_x10'):
                    gps.pop(k,None)
            for k in ('sats','hdop_x10','vdop_x10','speed_cms','heading_cdeg'):
                if gps.get(k)==(65535 if k in ('speed_cms','heading_cdeg') else 255):gps.pop(k)
            gps['sample_age_ms']=100*data[b+19]
            if status:status.pop('battery_pct',None)
            if pct<=100:
                if status is None:status={}
                status['battery_pct']=pct
    return dict(frame_schema='LRN1', observer_id=observer, observer_boot=boot, report_seq=seq,
                snapshot_at_ms=stamp, wifi_group=group, node_number=number or None,
                report_period_ms=period, tx_delay_ms=delay if flags & 4 else None,
                total_rows=total, truncated=bool(flags & 1) or legacy_truncated,
                nd_table_full=bool(flags & 2), neighbors=rows, status=status, gps=gps,
                transport_age_ms=None, evidence='state_at_source_snapshot')
