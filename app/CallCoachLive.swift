// Call Coach Live.app: a small menu bar app.
//   (no argument)  shows the menu bar icon, runs the coach's server as its child, and opens the page
//   listen         writes live audio to stdout: 16 kHz, 16-bit, 2 channels. Left is the mic (you), right is what the Mac is playing (them)
//   permissions    asks macOS for the mic and for system audio once, and writes down what is allowed
//   who            prints which apps are using the mic
//   text <pdf>     prints the words in a PDF
//   trash <path>   moves something to the Trash
// It is an app, not a script, because macOS ties the mic and system-audio permissions to an app's identity.
import AVFoundation
import AppKit
import CoreAudio
import Foundation
import PDFKit

let home = URL(fileURLWithPath: ProcessInfo.processInfo.environment["COACH_HOME"] ?? NSHomeDirectory() + "/Library/Application Support/Call Coach Live")
let port = ProcessInfo.processInfo.environment["COACH_PORT"] ?? "8777"
let system = AudioObjectID(kAudioObjectSystemObject)

func address(_ s: AudioObjectPropertySelector) -> AudioObjectPropertyAddress {
    AudioObjectPropertyAddress(mSelector: s, mScope: kAudioObjectPropertyScopeGlobal, mElement: kAudioObjectPropertyElementMain)
}
func value<T>(_ id: AudioObjectID, _ s: AudioObjectPropertySelector, _ fallback: T) -> T {
    var a = address(s), v = fallback, n = UInt32(MemoryLayout<T>.size)
    return withUnsafeMutablePointer(to: &v) { AudioObjectGetPropertyData(id, &a, 0, nil, &n, $0) } == noErr ? v : fallback
}
func say(_ text: String) { FileHandle.standardError.write((text + "\n").data(using: .utf8)!) }

// ---- who is using the mic ----
func micUsers() -> [String] {
    var a = address(kAudioHardwarePropertyProcessObjectList), n: UInt32 = 0
    guard AudioObjectGetPropertyDataSize(system, &a, 0, nil, &n) == noErr else { return [] }
    var ids = [AudioObjectID](repeating: 0, count: Int(n) / MemoryLayout<AudioObjectID>.size)
    guard AudioObjectGetPropertyData(system, &a, 0, nil, &n, &ids) == noErr else { return [] }
    return Set(ids.filter { value($0, kAudioProcessPropertyIsRunningInput, UInt32(0)) == 1 }
        .map { value($0, kAudioProcessPropertyBundleID, "" as CFString) as String }.filter { !$0.isEmpty }).sorted()
}

// ---- listening ----
final class Lane {                      // 16 kHz mono samples waiting to go out
    private var samples: [Int16] = [], lock = NSLock()
    private var converter: AVAudioConverter?
    private let target = AVAudioFormat(commonFormat: .pcmFormatInt16, sampleRate: 16000, channels: 1, interleaved: true)!
    private(set) var heard = false
    func add(_ b: AVAudioPCMBuffer) {
        if converter == nil || converter!.inputFormat != b.format { converter = AVAudioConverter(from: b.format, to: target) }
        guard let c = converter, let out = AVAudioPCMBuffer(pcmFormat: target, frameCapacity: AVAudioFrameCount(Double(b.frameLength) * 16000 / b.format.sampleRate) + 32) else { return }
        var given = false
        c.convert(to: out, error: nil) { _, status in
            if given { status.pointee = .noDataNow; return nil }
            given = true; status.pointee = .haveData; return b
        }
        let new = Array(UnsafeBufferPointer(start: out.int16ChannelData![0], count: Int(out.frameLength)))
        lock.lock(); samples += new
        if !heard && new.contains(where: { abs(Int($0)) > 20 }) { heard = true }
        if samples.count > 16000 { samples.removeFirst(samples.count - 16000) }      // never more than a second behind
        lock.unlock()
    }
    func take(_ n: Int) -> [Int16] {
        lock.lock(); defer { lock.unlock() }
        let k = min(n, samples.count), out = Array(samples.prefix(k)); samples.removeFirst(k)
        return out + [Int16](repeating: 0, count: n - k)
    }
}

final class SystemAudio {               // everything the Mac plays, without muting it
    private var tap = AudioObjectID(kAudioObjectUnknown), device = AudioObjectID(kAudioObjectUnknown), proc: AudioDeviceIOProcID?
    func start(into lane: Lane) -> Bool {
        let d = CATapDescription(stereoGlobalTapButExcludeProcesses: [])
        d.uuid = UUID(); d.isPrivate = true; d.muteBehavior = .unmuted; d.name = "Call Coach Live"
        guard AudioHardwareCreateProcessTap(d, &tap) == noErr else { return false }
        let output: AudioObjectID = value(system, kAudioHardwarePropertyDefaultOutputDevice, 0)
        let uid = value(output, kAudioDevicePropertyDeviceUID, "" as CFString) as String
        let plan: [String: Any] = [
            kAudioAggregateDeviceNameKey: "Call Coach Live", kAudioAggregateDeviceUIDKey: UUID().uuidString, kAudioAggregateDeviceMainSubDeviceKey: uid,
            kAudioAggregateDeviceIsPrivateKey: true, kAudioAggregateDeviceIsStackedKey: false, kAudioAggregateDeviceTapAutoStartKey: true,
            kAudioAggregateDeviceSubDeviceListKey: [[kAudioSubDeviceUIDKey: uid]],
            kAudioAggregateDeviceTapListKey: [[kAudioSubTapUIDKey: d.uuid.uuidString, kAudioSubTapDriftCompensationKey: true]]]
        guard AudioHardwareCreateAggregateDevice(plan as CFDictionary, &device) == noErr else { stop(); return false }
        var f = value(tap, kAudioTapPropertyFormat, AudioStreamBasicDescription())
        guard let format = AVAudioFormat(streamDescription: &f) else { stop(); return false }
        let made = AudioDeviceCreateIOProcIDWithBlock(&proc, device, DispatchQueue(label: "system-audio")) { _, data, _, _, _ in
            if let b = AVAudioPCMBuffer(pcmFormat: format, bufferListNoCopy: data, deallocator: nil) { lane.add(b) }
        }
        guard made == noErr, AudioDeviceStart(device, proc) == noErr else { stop(); return false }
        return true
    }
    func stop() {
        if let p = proc { AudioDeviceStop(device, p); AudioDeviceDestroyIOProcID(device, p); proc = nil }
        if device != kAudioObjectUnknown { AudioHardwareDestroyAggregateDevice(device); device = AudioObjectID(kAudioObjectUnknown) }
        if tap != kAudioObjectUnknown { AudioHardwareDestroyProcessTap(tap); tap = AudioObjectID(kAudioObjectUnknown) }
    }
}

final class Listener {
    let mic = Lane(), them = Lane(), sound = SystemAudio()
    private var engine = AVAudioEngine()
    private(set) var micOn = false, soundOn = false
    func startMic() {
        engine = AVAudioEngine()
        let input = engine.inputNode, format = input.outputFormat(forBus: 0)
        guard format.sampleRate > 0 else { micOn = false; return }
        input.installTap(onBus: 0, bufferSize: 2048, format: format) { [mic] b, _ in mic.add(b) }
        micOn = (try? engine.start()) != nil
    }
    func start() {
        startMic()
        soundOn = sound.start(into: them)
        // plugging in or taking off headphones changes the devices: start both again
        NotificationCenter.default.addObserver(forName: .AVAudioEngineConfigurationChange, object: nil, queue: .main) { [weak self] _ in
            guard let s = self else { return }
            s.engine.inputNode.removeTap(onBus: 0); s.engine.stop(); s.startMic()
        }
        var a = address(kAudioHardwarePropertyDefaultOutputDevice)
        AudioObjectAddPropertyListenerBlock(system, &a, .main) { [weak self] _, _ in
            guard let s = self else { return }
            s.sound.stop(); s.soundOn = s.sound.start(into: s.them)
        }
    }
}

func allowMic() -> Bool {
    let wait = DispatchSemaphore(value: 0); var ok = false
    AVCaptureDevice.requestAccess(for: .audio) { ok = $0; wait.signal() }
    wait.wait(); return ok
}

func listen() -> Never {
    signal(SIGPIPE, SIG_DFL)            // the reader went away: stop
    let l = Listener()
    if !allowMic() { say("mic: not allowed") }
    l.start()
    say("listening: mic \(l.micOn) system-audio \(l.soundOn)")
    let out = FileHandle.standardOutput, timer = DispatchSource.makeTimerSource(queue: DispatchQueue(label: "out"))
    timer.schedule(deadline: .now() + 0.3, repeating: 0.1)
    timer.setEventHandler {
        let a = l.mic.take(1600), b = l.them.take(1600)
        var both = [Int16](repeating: 0, count: 3200)
        for i in 0..<1600 { both[2 * i] = a[i]; both[2 * i + 1] = b[i] }
        both.withUnsafeBytes { out.write(Data($0)) }
    }
    timer.resume()
    RunLoop.main.run(); exit(0)
}

func permissions() -> Never {
    let mic = allowMic()
    let l = Listener(); l.start()
    let ding = Process(); ding.executableURL = URL(fileURLWithPath: "/usr/bin/afplay"); ding.arguments = ["/System/Library/Sounds/Glass.aiff"]
    let end = Date().addingTimeInterval(60)
    while !l.them.heard && Date() < end {           // macOS plays silence into the tap until Allow is clicked
        if !ding.isRunning { let d = Process(); d.executableURL = ding.executableURL; d.arguments = ding.arguments; try? d.run() }
        RunLoop.main.run(until: Date().addingTimeInterval(2.5))
        if !l.them.heard { l.sound.stop(); _ = l.sound.start(into: l.them) }
    }
    let line = try! JSONSerialization.data(withJSONObject: ["mic": mic, "system_audio": l.them.heard], options: .sortedKeys)
    try? FileManager.default.createDirectory(at: home, withIntermediateDirectories: true)
    try? line.write(to: home.appendingPathComponent("permissions.json"))
    l.sound.stop(); print(String(data: line, encoding: .utf8)!); exit(mic && l.them.heard ? 0 : 1)
}

// ---- the menu bar app ----
final class Menu: NSObject, NSApplicationDelegate {
    private var item: NSStatusItem!, server: Process?, pipe = Pipe(), quitting = false, tries = 0

    func applicationDidFinishLaunching(_ n: Notification) {
        item = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
        let image = NSImage(systemSymbolName: "text.bubble", accessibilityDescription: "Call Coach")
        image?.isTemplate = true
        item.button?.image = image
        let menu = NSMenu()
        menu.addItem(withTitle: "Open Call Coach", action: #selector(open), keyEquivalent: "o").target = self
        menu.addItem(.separator())
        menu.addItem(withTitle: "Quit Call Coach", action: #selector(quit), keyEquivalent: "q").target = self
        item.menu = menu
        startServer()
        if ProcessInfo.processInfo.environment["COACH_NO_OPEN"] != "1" { DispatchQueue.main.asyncAfter(deadline: .now() + 1.5) { self.open() } }
    }
    func applicationShouldHandleReopen(_ s: NSApplication, hasVisibleWindows: Bool) -> Bool { open(); return false }

    private func startServer() {
        let p = Process(); pipe = Pipe()
        p.executableURL = home.appendingPathComponent("venv/bin/python")
        p.arguments = ["-m", "coach.server"]
        p.currentDirectoryURL = home.appendingPathComponent("code")
        var env = ProcessInfo.processInfo.environment
        env["COACH_APP"] = Bundle.main.executablePath; env["COACH_HOME"] = home.path; env["COACH_PORT"] = port; env["COACH_PARENT"] = "1"
        p.environment = env
        p.standardInput = pipe
        p.terminationHandler = { [weak self] _ in
            DispatchQueue.main.asyncAfter(deadline: .now() + 2) {
                guard let s = self, !s.quitting else { return }
                s.tries += 1
                if s.tries < 5 { s.startServer() } else { s.trouble() }
            }
        }
        do { try p.run(); server = p } catch { trouble() }
    }
    private func trouble() {
        let a = NSAlert(); a.messageText = "Call Coach can't start"
        a.informativeText = "Run the install line from the instructions again. If it still happens, look at log.txt in Library/Application Support/Call Coach Live."
        NSApp.activate(ignoringOtherApps: true); a.runModal()
    }
    @objc func open() {
        guard let k = try? String(contentsOf: home.appendingPathComponent("token"), encoding: .utf8).trimmingCharacters(in: .whitespacesAndNewlines),
              let url = URL(string: "http://127.0.0.1:\(port)/?k=\(k)") else {
            DispatchQueue.main.asyncAfter(deadline: .now() + 1) { if !self.quitting { self.open() } }
            return
        }
        NSWorkspace.shared.open(url)
    }
    @objc func quit() { NSApp.terminate(nil) }
    func applicationWillTerminate(_ n: Notification) {
        quitting = true
        try? pipe.fileHandleForWriting.close()       // the server stops listening and leaves when this closes
        server?.waitUntilExit()
    }
}

let args = Array(CommandLine.arguments.dropFirst())
switch args.first {
case "listen": listen()
case "permissions": permissions()
case "who": print(micUsers().joined(separator: "\n")); exit(0)
case "text":
    guard args.count > 1, let pdf = PDFDocument(url: URL(fileURLWithPath: args[1])), !pdf.isLocked else { exit(1) }
    print((0..<pdf.pageCount).compactMap { pdf.page(at: $0)?.string }.joined(separator: "\n\n")); exit(0)
case "trash":
    guard args.count > 1, (try? FileManager.default.trashItem(at: URL(fileURLWithPath: args[1]), resultingItemURL: nil)) != nil else { exit(1) }
    exit(0)
default:
    let app = NSApplication.shared, menu = Menu()
    app.delegate = menu
    app.setActivationPolicy(.accessory)
    app.run()
}
