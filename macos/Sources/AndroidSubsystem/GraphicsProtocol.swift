import Foundation
import AeroGraphics

struct GraphicsProtocolFailure: LocalizedError { let message: String; var errorDescription: String? { message } }

struct SurfaceFrame {
    let width: Int
    let height: Int
    let rowBytes: Int
    let timestamp: UInt64
    let pixels: Data
    static func decode(_ payload: Data) throws -> SurfaceFrame {
        let headerSize = Int(AERO_FRAME_HEADER_SIZE)
        guard payload.count >= headerSize else { throw GraphicsProtocolFailure(message: L10n.t("gfx.header_short")) }
        var header = AeroFrameHeader()
        let valid = payload.withUnsafeBytes { bytes in
            aero_parse_frame(bytes.bindMemory(to: UInt8.self).baseAddress, bytes.count, &header)
        }
        guard valid else { throw GraphicsProtocolFailure(message: L10n.t("gfx.frame_size")) }
        return SurfaceFrame(width: Int(header.width), height: Int(header.height), rowBytes: Int(header.row_bytes),
                            timestamp: header.timestamp, pixels: Data(payload.dropFirst(headerSize)))
    }
}

func decodeSurfacePacketHeader(_ data: Data) -> AeroPacketHeader? {
    var header = AeroPacketHeader()
    let valid = data.withUnsafeBytes { bytes in
        aero_parse_packet_header(bytes.bindMemory(to: UInt8.self).baseAddress, bytes.count, &header)
    }
    return valid ? header : nil
}

