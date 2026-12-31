import CoreGraphics
import Foundation
import Vision

// macOS 轻量 UI 事件与截图 OCR 工具（无需 System Events 辅助功能权限）
// 用法：
//   mac_ui.swift click X Y          # 在全局坐标（点）单击
//   mac_ui.swift mouse X Y          # 移动鼠标
//   mac_ui.swift key CODE           # 按下并释放按键（如 36=回车, 53=Esc）
//   mac_ui.swift type "文本"         # 输入 Unicode 文本
//   mac_ui.swift ocr PNG路径         # 对截图做文字识别，输出 文本 | x,y,w,h（像素坐标）
//   mac_ui.swift windows             # 列出所有窗口：owner | x,y,w,h | title
//   mac_ui.swift color PNG X Y       # 读取截图像素颜色，输出 r,g,b
//   mac_ui.swift scroll X Y DELTA    # 滚动（DELTA 负值向下、正值向上）

func post(_ event: CGEvent?) {
    guard let e = event else { exit(1) }
    e.post(tap: .cghidEventTap)
}

func number(_ s: String) -> Double? { Double(s) }

let args = CommandLine.arguments
guard args.count >= 2 else {
    print("usage: mac_ui.swift click|mouse|key|type|ocr ...")
    exit(2)
}

switch args[1] {
case "click":
    guard args.count >= 4, let x = number(args[2]), let y = number(args[3]) else { exit(2) }
    let p = CGPoint(x: x, y: y)
    post(CGEvent(mouseEventSource: nil, mouseType: .mouseMoved, mouseCursorPosition: p, mouseButton: .left))
    usleep(60000)
    post(CGEvent(mouseEventSource: nil, mouseType: .leftMouseDown, mouseCursorPosition: p, mouseButton: .left))
    usleep(60000)
    post(CGEvent(mouseEventSource: nil, mouseType: .leftMouseUp, mouseCursorPosition: p, mouseButton: .left))
    print("clicked \(x),\(y)")

case "mouse":
    guard args.count >= 4, let x = number(args[2]), let y = number(args[3]) else { exit(2) }
    let p = CGPoint(x: x, y: y)
    post(CGEvent(mouseEventSource: nil, mouseType: .mouseMoved, mouseCursorPosition: p, mouseButton: .left))
    print("moved \(x),\(y)")

case "key":
    guard args.count >= 3, let code = Int(args[2]) else { exit(2) }
    post(CGEvent(keyboardEventSource: nil, virtualKey: CGKeyCode(code), keyDown: true))
    usleep(50000)
    post(CGEvent(keyboardEventSource: nil, virtualKey: CGKeyCode(code), keyDown: false))
    print("key \(code)")

case "cmdkey":
    guard args.count >= 3, let code = Int(args[2]) else { exit(2) }
    let down = CGEvent(keyboardEventSource: nil, virtualKey: CGKeyCode(code), keyDown: true)
    let up = CGEvent(keyboardEventSource: nil, virtualKey: CGKeyCode(code), keyDown: false)
    down?.flags = .maskCommand
    up?.flags = .maskCommand
    post(down)
    usleep(50000)
    post(up)
    print("cmdkey \(code)")

case "type":
    guard args.count >= 3 else { exit(2) }
    let text = args[2]
    let src = CGEventSource(stateID: .hidSystemState)
    for scalar in text.unicodeScalars {
        var u = UInt16(scalar.value)
        withUnsafePointer(to: &u) { ptr in
            let down = CGEvent(keyboardEventSource: src, virtualKey: 0, keyDown: true)
            let up = CGEvent(keyboardEventSource: src, virtualKey: 0, keyDown: false)
            down?.keyboardSetUnicodeString(stringLength: 1, unicodeString: ptr)
            up?.keyboardSetUnicodeString(stringLength: 1, unicodeString: ptr)
            post(down)
            usleep(15000)
            post(up)
            usleep(15000)
        }
    }
    print("typed")

case "ocr":
    guard args.count >= 3 else { exit(2) }
    let url = URL(fileURLWithPath: args[2])
    guard let img = CGImageSourceCreateWithURL(url as CFURL, nil),
          let cg = CGImageSourceCreateImageAtIndex(img, 0, nil) else {
        fputs("无法读取图片\n", stderr); exit(1)
    }
    let req = VNRecognizeTextRequest()
    req.recognitionLevel = .accurate
    req.recognitionLanguages = ["zh-Hans", "en-US"]
    req.usesLanguageCorrection = false
    let handler = VNImageRequestHandler(cgImage: cg, options: [:])
    try handler.perform([req])
    let h = CGFloat(cg.height)
    for obs in req.results ?? [] {
        guard let top = obs.topCandidates(1).first else { continue }
        let b = obs.boundingBox
        let x = b.origin.x * CGFloat(cg.width)
        let y = h - (b.origin.y + b.height) * h
        let w = b.width * CGFloat(cg.width)
        let hh = b.height * h
        print("\(top.string) | \(Int(x)),\(Int(y)),\(Int(w)),\(Int(hh))")
    }

case "color":
    guard args.count >= 5, let x = Int(args[3]), let y = Int(args[4]) else { exit(2) }
    let url = URL(fileURLWithPath: args[2])
    guard let src = CGImageSourceCreateWithURL(url as CFURL, nil),
          let img = CGImageSourceCreateImageAtIndex(src, 0, nil),
          let data = img.dataProvider?.data as Data? else {
        fputs("无法读取截图\n", stderr); exit(1)
    }
    let bpp = img.bitsPerPixel / 8
    let stride = img.bytesPerRow
    guard bpp >= 3, x >= 0, y >= 0, x < img.width, y < img.height else { exit(2) }
    let offset = y * stride + x * bpp
    let bytes = [UInt8](data)
    let b = bytes[offset], g = bytes[offset + 1], r = bytes[offset + 2]
    print("\(r),\(g),\(b)")

case "scroll":
    guard args.count >= 5, let x = number(args[2]), let y = number(args[3]),
          let delta = Int(args[4]) else { exit(2) }
    let p = CGPoint(x: x, y: y)
    post(CGEvent(mouseEventSource: nil, mouseType: .mouseMoved, mouseCursorPosition: p, mouseButton: .left))
    usleep(60000)
    if let e = CGEvent(scrollWheelEvent2Source: nil, units: .pixel, wheelCount: 1,
                       wheel1: Int32(delta), wheel2: 0, wheel3: 0) {
        e.post(tap: .cghidEventTap)
    }
    print("scrolled \(x),\(y) \(delta)")

case "windows":
    let list = CGWindowListCopyWindowInfo([.optionOnScreenOnly, .excludeDesktopElements], kCGNullWindowID) as? [[String: Any]] ?? []
    for info in list {
        let owner = info[kCGWindowOwnerName as String] as? String ?? ""
        let title = info[kCGWindowName as String] as? String ?? ""
        let bounds = info[kCGWindowBounds as String] as? [String: Any] ?? [:]
        let x = bounds["X"] as? Int ?? 0
        let y = bounds["Y"] as? Int ?? 0
        let w = bounds["Width"] as? Int ?? 0
        let h = bounds["Height"] as? Int ?? 0
        if w > 100 && h > 100 {
            print("\(owner) | \(x),\(y),\(w),\(h) | \(title)")
        }
    }

default:
    print("unknown command: \(args[1])")
    exit(2)
}
