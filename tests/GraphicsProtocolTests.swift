import Foundation

@main
struct GraphicsProtocolTests {
    static func require(_ condition: @autoclosure () -> Bool, _ message: String) throws {
        if !condition() { throw GraphicsProtocolFailure(message: message) }
    }
    static func reject(_ payload: Data) throws {
        do { _ = try SurfaceFrame.decode(payload) }
        catch { return }
        throw GraphicsProtocolFailure(message: "Invalid frame was accepted")
    }
    static func main() throws {
        let packet = try Data(contentsOf: URL(fileURLWithPath: CommandLine.arguments[1]))
        let header = decodeSurfacePacketHeader(packet.prefix(5))
        try require(header?.type == 1, "Wrong packet type")
        try require(header?.length == UInt32(packet.count - 5), "Wire length mismatch")
        try require(decodeSurfacePacketHeader(Data([3, 0, 1, 0, 0]))?.length == 65536, "Maximum control packet rejected")
        for invalid in [[1, 0, 0, 0], [1, 0, 0, 0, 0], [1, 255, 0, 0, 1], [3, 0, 1, 0, 1], [2, 0, 0, 0, 1]] {
            try require(decodeSurfacePacketHeader(Data(invalid.map(UInt8.init))) == nil, "Invalid packet header accepted")
        }
        let body = packet.subdata(in: 5..<packet.count)
        let frame = try SurfaceFrame.decode(body)
        try require(frame.width == 320 && frame.height == 480 && frame.rowBytes == 1280, "Dimensions mismatch")
        try require(frame.timestamp == 1234567891234, "Timestamp endian mismatch")
        try require(Array(frame.pixels.prefix(4)) == [255, 0, 128, 255], "RGBA byte order mismatch")
        try reject(Data())
        try reject(body.prefix(19))
        try reject(body.dropLast())
        var wrongStride = body; wrongStride[11] = 1; try reject(wrongStride)
        var enormousWidth = body; enormousWidth[0] = 255; try reject(enormousWidth)
        var tooSmall = body; tooSmall[0] = 0; tooSmall[1] = 0; tooSmall[2] = 0; tooSmall[3] = 1; try reject(tooSmall)
        var trailing = body; trailing.append(0); try reject(trailing)
        if CommandLine.arguments.count > 2 {
            let widgetPacket = try Data(contentsOf: URL(fileURLWithPath: CommandLine.arguments[2]))
            let widgetHeader = decodeSurfacePacketHeader(widgetPacket.prefix(5))
            try require(widgetHeader?.type == 1 && widgetHeader?.length == UInt32(widgetPacket.count - 5), "Invalid widget envelope")
            let widget = try SurfaceFrame.decode(widgetPacket.subdata(in: 5..<widgetPacket.count))
            try require(widget.width == 64 && widget.height == 96 && widget.rowBytes == 256, "Small widget frame was rejected")
            var belowMinimum = Data(repeating: 0, count: 20 + 63 * 96 * 4)
            belowMinimum.replaceSubrange(0..<12, with: [0, 0, 0, 63, 0, 0, 0, 96, 0, 0, 0, 252])
            try reject(belowMinimum)
        }
        print("PASS: Android frames decoded through the Rust protocol module, including invalid headers and frames")
    }
}
