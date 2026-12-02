import AppKit
import Carbon
import Foundation

// Register one system hotkey. Carbon delivers both its down and up events.
_ = NSApplication.shared.setActivationPolicy(.accessory)
let signature: OSType = 0x4F445454
var ref: EventHotKeyRef?
var events = [EventTypeSpec(eventClass: OSType(kEventClassKeyboard), eventKind: UInt32(kEventHotKeyPressed)),
              EventTypeSpec(eventClass: OSType(kEventClassKeyboard), eventKind: UInt32(kEventHotKeyReleased))]
InstallEventHandler(GetApplicationEventTarget(), { _, event, _ in
    guard let event = event else { return noErr }
    print(GetEventKind(event) == UInt32(kEventHotKeyPressed) ? "down" : "up")
    fflush(stdout)
    return noErr
}, 2, &events, nil, nil)
let status = RegisterEventHotKey(UInt32(kVK_Space), UInt32(controlKey | optionKey),
                                 EventHotKeyID(signature: signature, id: 1),
                                 GetApplicationEventTarget(), 0, &ref)
guard status == noErr else { exit(1) }
let parent = getppid()
Timer.scheduledTimer(withTimeInterval: 1.0, repeats: true) { _ in
    if getppid() != parent { exit(0) }
}
NSApplication.shared.run()
