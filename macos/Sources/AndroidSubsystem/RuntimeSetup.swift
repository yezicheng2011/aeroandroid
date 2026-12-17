import AppKit
import SwiftUI

/// Files the controller treats as "the Android runtime is on this Mac".
enum RuntimePresence {
    static var root: URL {
        FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent("Library/Application Support/AndroidSubsystem")
    }
    static var isInstalled: Bool {
        let root = root
        let fm = FileManager.default
        return fm.isExecutableFile(atPath: root.appendingPathComponent("sdk/emulator/emulator").path)
            && fm.isExecutableFile(atPath: root.appendingPathComponent("runtime/bin/scrcpy").path)
            && fm.fileExists(atPath: root.appendingPathComponent("installed-runtime.json").path)
    }
}

struct SetupFailure: LocalizedError, Sendable {
    let message: String
    var errorDescription: String? { message }
}

/// Collects installer stderr. Progress lines are forwarded; everything else is kept for errors.
final class SetupEvents: @unchecked Sendable {
    private let lock = NSLock()
    private var notes: [String] = []
    private var mirror: String?
    var onProgress: (String) -> Void = { _ in }
    func line(_ line: String) {
        if line.hasPrefix("AERO_MIRROR\t") {
            let code = String(line.dropFirst("AERO_MIRROR\t".count)).trimmingCharacters(in: .whitespacesAndNewlines)
            lock.lock()
            mirror = code
            lock.unlock()
            onProgress(line)
        } else if line.hasPrefix("AERO_PROGRESS\t") {
            onProgress(line)
        } else if !line.isEmpty {
            lock.lock()
            notes.append(line)
            lock.unlock()
        }
    }
    func chosenMirror() -> String? {
        lock.lock()
        defer { lock.unlock() }
        return mirror
    }
    func failureText() -> String {
        lock.lock()
        defer { lock.unlock() }
        let tail = notes.suffix(12).joined(separator: "\n")
        return tail.isEmpty ? L10n.t("setup.failed") : tail
    }
}

enum SetupPhase {
    case intro, license, working, failed
}

@MainActor
final class RuntimeSetupModel: ObservableObject {
    @Published var needed: Bool
    @Published var phase: SetupPhase = .intro
    @Published var fraction: Double?
    @Published var message = ""
    @Published var licenseText = ""
    @Published var mirrorLabel = ""
    @Published var mirrorCode = "auto"
    @Published var error: String?
    @Published var busy = false
    @Published var scriptReady: Bool
    @Published var pythonMissing: Bool
    private var confirmed = false
    private var offlineCache: URL?

    init() {
        scriptReady = FileManager.default.fileExists(atPath: Self.scriptURL().path)
        pythonMissing = Self.pythonPath() == nil
        needed = !RuntimePresence.isInstalled
    }

    func recheckTools() {
        pythonMissing = Self.pythonPath() == nil
        scriptReady = FileManager.default.fileExists(atPath: Self.scriptURL().path)
        error = nil
    }

    /// When the runtime files are already present, ask the bundled script whether they match
    /// the pinned fingerprint. A mismatch (an older Android setup) opens the in-app installer.
    func confirmInstalledRuntime() async {
        guard !confirmed else { return }
        confirmed = true
        guard RuntimePresence.isInstalled, scriptReady, Self.pythonPath() != nil else { return }
        do {
            let text = try await launch(["status"])
            guard let data = text.data(using: .utf8),
                  let json = try JSONSerialization.jsonObject(with: data) as? [String: Any] else { return }
            if json["installed"] as? Bool == false {
                needed = true
                phase = .intro
            }
        } catch {
            // The file check already allowed the main window. A status glitch should not block it.
        }
    }

    func chooseOfflineCache() {
        let panel = NSOpenPanel()
        panel.message = L10n.t("setup.cache_prompt")
        panel.canChooseFiles = false
        panel.canChooseDirectories = true
        guard panel.runModal() == .OK, let url = panel.url else { return }
        startLicense(from: url)
    }

    func startLicense(from cache: URL? = nil) {
        guard !busy, scriptReady, !pythonMissing else { return }
        busy = true
        error = nil
        licenseText = ""
        offlineCache = cache
        mirrorLabel = cache.map { L10n.t("setup.source_local", $0.lastPathComponent) } ?? ""
        phase = .working
        fraction = nil
        message = L10n.t(cache == nil ? "setup.checking" : "setup.checking_cache")
        let source = cache.map { ["--offline", "--cache", $0.path] } ?? ["--mirror", "auto"]
        Task {
            do {
                let text = try await self.launch(["license"] + source)
                self.licenseText = text.trimmingCharacters(in: .whitespacesAndNewlines)
                if self.licenseText.isEmpty {
                    throw BridgeFailure(message: L10n.t("setup.license_empty"))
                }
                self.rememberMirror()
                self.fraction = nil
                self.phase = .license
            } catch {
                self.error = error.localizedDescription
                self.phase = .failed
            }
            self.busy = false
        }
    }

    func acceptAndInstall() {
        guard !busy, scriptReady, !pythonMissing else { return }
        busy = true
        error = nil
        phase = .working
        fraction = 0
        let cache = offlineCache
        message = L10n.t(cache == nil ? "setup.working" : "setup.install_local")
        let source = cache.map { ["--offline", "--cache", $0.path] } ?? ["--mirror", mirrorCode]
        Task {
            do {
                if cache == nil { _ = try await self.launch(["download"] + source) }
                _ = try await self.launch(["install", "--accept-sdk-license"] + source)
                self.fraction = 1
                self.needed = false
            } catch {
                self.error = error.localizedDescription
                self.phase = .failed
            }
            self.busy = false
        }
    }

    func retry() {
        if licenseText.isEmpty { startLicense(from: offlineCache) } else { acceptAndInstall() }
    }

    var usesOfflineCache: Bool { offlineCache != nil }

    func apply(_ line: String) {
        if line.hasPrefix("AERO_MIRROR\t") {
            let code = String(line.dropFirst("AERO_MIRROR\t".count)).trimmingCharacters(in: .whitespacesAndNewlines)
            if code == "cn" || code == "global" { mirrorCode = code }
            mirrorLabel = code == "cn" ? L10n.t("setup.mirror_cn") : L10n.t("setup.mirror_official")
            return
        }
        guard line.hasPrefix("AERO_PROGRESS\t") else { return }
        let parts = line.components(separatedBy: "\t")
        guard parts.count >= 3, let value = Double(parts[1]) else { return }
        fraction = min(1, max(0, value))
        message = parts.dropFirst(2).joined(separator: " ")
    }

    private var lastEvents: SetupEvents?
    private func rememberMirror() {
        if let code = lastEvents?.chosenMirror(), code == "cn" || code == "global" {
            mirrorCode = code
            mirrorLabel = code == "cn" ? L10n.t("setup.mirror_cn") : L10n.t("setup.mirror_official")
        }
    }
    private func launch(_ args: [String]) async throws -> String {
        let events = SetupEvents()
        lastEvents = events
        events.onProgress = { [weak self, weak events] line in
            DispatchQueue.main.async {
                guard let self, self.phase == .working, self.lastEvents === events else { return }
                self.apply(line)
            }
        }
        guard let python = Self.pythonPath() else {
            pythonMissing = true
            throw BridgeFailure(message: L10n.t("setup.missing_python"))
        }
        let script = Self.scriptURL().path
        guard FileManager.default.fileExists(atPath: script) else {
            scriptReady = false
            throw BridgeFailure(message: L10n.t("setup.missing_script"))
        }
        return try await Task.detached(priority: .userInitiated) {
            try Self.runProcess(python: python, script: script, arguments: args, events: events)
        }.value
    }

    nonisolated private static func runProcess(python: String, script: String, arguments: [String],
                                                events: SetupEvents) throws -> String {
        let process = Process()
        process.executableURL = URL(fileURLWithPath: python)
        process.arguments = [script] + arguments
        let output = Pipe()
        let errors = Pipe()
        process.standardOutput = output
        process.standardError = errors
        var env = ProcessInfo.processInfo.environment
        env["PYTHONUNBUFFERED"] = "1"
        env["PATH"] = "/usr/bin:/bin:/usr/sbin:/sbin:/opt/homebrew/bin:/usr/local/bin"
        process.environment = env
        try process.run()
        let group = DispatchGroup()
        group.enter()
        DispatchQueue.global().async {
            Self.consume(errors.fileHandleForReading) { events.line($0) }
            group.leave()
        }
        let data = output.fileHandleForReading.readDataToEndOfFile()
        process.waitUntilExit()
        group.wait()
        if process.terminationStatus != 0 {
            throw SetupFailure(message: events.failureText())
        }
        return String(decoding: data, as: UTF8.self)
    }

    nonisolated private static func consume(_ handle: FileHandle, onLine: (String) -> Void) {
        var pending = Data()
        while true {
            let chunk = handle.availableData
            if chunk.isEmpty { break }
            pending.append(chunk)
            while let newline = pending.firstIndex(of: 10) {
                let lineData = pending.prefix(upTo: newline)
                pending.removeSubrange(pending.startIndex...newline)
                var line = String(decoding: lineData, as: UTF8.self)
                if line.hasSuffix("\r") { line.removeLast() }
                onLine(line)
            }
        }
        if !pending.isEmpty {
            onLine(String(decoding: pending, as: UTF8.self))
        }
    }

    static func scriptURL() -> URL {
        AppBundle.manager.appendingPathComponent("Contents/Resources/scripts/install-runtime.py")
    }

    static func pythonPath() -> String? {
        ["/usr/bin/python3", "/opt/homebrew/bin/python3", "/usr/local/bin/python3"]
            .first { FileManager.default.isExecutableFile(atPath: $0) }
    }
}

struct RuntimeSetupView: View {
    @EnvironmentObject var setup: RuntimeSetupModel

    var body: some View {
        VStack(spacing: 0) {
            ScrollView {
                VStack(alignment: .leading, spacing: 22) {
                    VStack(spacing: 12) {
                        LogoView().frame(width: 72, height: 72).accessibilityHidden(true)
                        Text(L10n.t("setup.title")).font(.largeTitle.bold()).accessibilityAddTraits(.isHeader)
                        Text(L10n.t("setup.body"))
                            .foregroundStyle(.secondary)
                            .multilineTextAlignment(.center)
                    }
                    .frame(maxWidth: .infinity)

                    if setup.phase == .intro || setup.phase == .failed {
                        GroupBox {
                            VStack(alignment: .leading, spacing: 8) {
                                Text(L10n.t("setup.requirements"))
                                Text(L10n.t("setup.auto_mirror"))
                            }
                            .font(.callout)
                            .foregroundStyle(.secondary)
                            .fixedSize(horizontal: false, vertical: true)
                            .padding(6)
                            .frame(maxWidth: .infinity, alignment: .leading)
                        } label: {
                            Label(L10n.t("setup.requirements_title"), systemImage: "info.circle")
                        }
                    }
                    if setup.phase == .license { license }
                    if setup.phase == .working { progress }
                    if !setup.mirrorLabel.isEmpty {
                        Label(setup.mirrorLabel, systemImage: setup.usesOfflineCache ? "externaldrive" : "network")
                            .font(.callout).foregroundStyle(.secondary)
                    }
                    if let error = setup.error {
                        Label(error, systemImage: "exclamationmark.triangle")
                            .font(.callout)
                            .foregroundStyle(.red)
                            .textSelection(.enabled)
                            .fixedSize(horizontal: false, vertical: true)
                    }
                }
                .padding(28)
                .frame(maxWidth: 640)
                .frame(maxWidth: .infinity)
            }

            if setup.phase != .working || !setup.scriptReady || setup.pythonMissing {
                Divider()
                HStack(spacing: 14) {
                    if !setup.scriptReady {
                        Text(L10n.t("setup.missing_script")).font(.callout).foregroundStyle(.secondary)
                    } else if setup.pythonMissing {
                        Text(L10n.t("setup.missing_python")).font(.callout).foregroundStyle(.secondary)
                    }
                    Spacer()
                    controls
                }
                .padding(.horizontal, 28)
                .padding(.vertical, 14)
                .frame(maxWidth: 640)
                .frame(maxWidth: .infinity)
                .background(.bar)
            }
        }
        .background(Color(nsColor: .windowBackgroundColor))
        .frame(minWidth: 620, minHeight: 500)
    }

    private var license: some View {
        GroupBox {
            VStack(alignment: .leading, spacing: 10) {
                Text(L10n.t("setup.license_body")).font(.callout).foregroundStyle(.secondary)
                ScrollView {
                    Text(setup.licenseText)
                        .font(.callout)
                        .textSelection(.enabled)
                        .frame(maxWidth: .infinity, alignment: .leading)
                        .padding(12)
                }
                .frame(height: 220)
                .background(Color(nsColor: .textBackgroundColor), in: RoundedRectangle(cornerRadius: 8))
            }
            .padding(6)
        } label: {
            Label(L10n.t("setup.license_title"), systemImage: "doc.text")
        }
    }

    @ViewBuilder private var progress: some View {
        if let fraction = setup.fraction {
            ProgressView(value: fraction, total: 1) {
                Text(setup.message.isEmpty ? L10n.t("setup.working") : setup.message)
                    .font(.callout)
            } currentValueLabel: {
                Text(L10n.t("setup.percent", Int((fraction * 100).rounded())))
                    .font(.caption).monospacedDigit().foregroundStyle(.secondary)
            }
            .progressViewStyle(.linear)
        } else {
            ProgressView {
                Text(setup.message.isEmpty ? L10n.t("setup.checking") : setup.message).font(.callout)
            }
            .controlSize(.small)
        }
    }

    @ViewBuilder private var controls: some View {
        if !setup.scriptReady {
            EmptyView()
        } else if setup.pythonMissing {
            Button(L10n.t("setup.retry")) { setup.recheckTools() }
                .buttonStyle(.borderedProminent)
                .disabled(setup.busy)
        } else {
            switch setup.phase {
            case .intro:
                Button(L10n.t("setup.choose_cache")) { setup.chooseOfflineCache() }
                    .disabled(setup.busy)
                Button(L10n.t("setup.start")) { setup.startLicense() }
                    .buttonStyle(.borderedProminent)
                    .disabled(setup.busy)
            case .license:
                Button(L10n.t(setup.usesOfflineCache ? "setup.accept_local" : "setup.accept")) { setup.acceptAndInstall() }
                    .buttonStyle(.borderedProminent)
                    .disabled(setup.busy)
            case .working:
                EmptyView()
            case .failed:
                Button(L10n.t("setup.choose_cache")) { setup.chooseOfflineCache() }
                    .disabled(setup.busy)
                if setup.usesOfflineCache {
                    Button(L10n.t("setup.start")) { setup.startLicense() }
                        .disabled(setup.busy)
                }
                Button(L10n.t("setup.retry")) { setup.retry() }
                    .buttonStyle(.borderedProminent)
                    .disabled(setup.busy)
            }
        }
    }
}
