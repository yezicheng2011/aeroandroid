//! Android surface protocol. The caller owns both the packet and the output.
use std::slice;

const MAX_SIDE: u32 = 2560;
const FRAME_HEADER: usize = 20;
const MAX_PAYLOAD: u32 = FRAME_HEADER as u32 + MAX_SIDE * MAX_SIDE * 4;

#[repr(C)]
pub struct Packet {
    kind: u8,
    length: u32,
}

#[repr(C)]
pub struct Frame {
    width: u32,
    height: u32,
    row_bytes: u32,
    timestamp: u64,
}

fn packet(bytes: &[u8]) -> Option<Packet> {
    let (&kind, rest) = bytes.split_first()?;
    let length = u32::from_be_bytes(rest.try_into().ok()?);
    match (kind, length) {
        (1, 1..=MAX_PAYLOAD) | (3, 1..=65536) => Some(Packet { kind, length }),
        _ => None,
    }
}

fn frame(bytes: &[u8]) -> Option<Frame> {
    let header = bytes.get(..FRAME_HEADER)?;
    let width = u32::from_be_bytes(header[..4].try_into().ok()?);
    let height = u32::from_be_bytes(header[4..8].try_into().ok()?);
    let row_bytes = u32::from_be_bytes(header[8..12].try_into().ok()?);
    if !(64..=MAX_SIDE).contains(&width)
        || !(64..=MAX_SIDE).contains(&height)
        || row_bytes != width * 4
        || bytes.len() != FRAME_HEADER + (row_bytes * height) as usize
    {
        return None;
    }
    let timestamp = u64::from_be_bytes(header[12..].try_into().ok()?);
    Some(Frame {
        width,
        height,
        row_bytes,
        timestamp,
    })
}

/// # Safety
/// Input must be readable for size bytes and out must point to a separate writable Packet.
#[no_mangle]
pub unsafe extern "C" fn aero_parse_packet_header(
    input: *const u8,
    size: usize,
    out: *mut Packet,
) -> bool {
    if input.is_null() || out.is_null() || size != 5 {
        return false;
    }
    let Some(header) = packet(slice::from_raw_parts(input, size)) else {
        return false;
    };
    out.write(header);
    true
}

/// # Safety
/// Input must be readable for size bytes and out must point to a separate writable Frame.
#[no_mangle]
pub unsafe extern "C" fn aero_parse_frame(input: *const u8, size: usize, out: *mut Frame) -> bool {
    if input.is_null() || out.is_null() || size > MAX_PAYLOAD as usize {
        return false;
    }
    let Some(header) = frame(slice::from_raw_parts(input, size)) else {
        return false;
    };
    out.write(header);
    true
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn limits_control_payload_before_allocation() {
        assert!(packet(&[3, 0, 1, 0, 0]).is_some());
        assert!(packet(&[3, 0, 1, 0, 1]).is_none());
        assert!(packet(&[1, 0, 0, 0, 0]).is_none());
        assert!(packet(&[2, 0, 0, 0, 1]).is_none());
    }

    #[test]
    fn widget_requires_exact_pixel_count() {
        let mut data = vec![0; FRAME_HEADER + 64 * 96 * 4];
        data[..12].copy_from_slice(&[0, 0, 0, 64, 0, 0, 0, 96, 0, 0, 1, 0]);
        assert_eq!(frame(&data).unwrap().row_bytes, 256);
        data.pop();
        assert!(frame(&data).is_none());
        assert!(frame(&[255; FRAME_HEADER]).is_none());
    }
}
