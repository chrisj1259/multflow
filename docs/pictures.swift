import WebKit
let a=CommandLine.arguments; let w=Double(a[2])!, h=Double(a[3])!
let app=NSApplication.shared; app.setActivationPolicy(.prohibited)
class D:NSObject,WKNavigationDelegate{func webView(_ v:WKWebView,didFinish n:WKNavigation!){DispatchQueue.main.asyncAfter(deadline:.now()+0.4){let c=WKSnapshotConfiguration();c.snapshotWidth=NSNumber(value:w)
v.takeSnapshot(with:c){i,_ in let r=NSBitmapImageRep(bitmapDataPlanes:nil,pixelsWide:Int(w*2),pixelsHigh:Int(h*2),bitsPerSample:8,samplesPerPixel:4,hasAlpha:true,isPlanar:false,colorSpaceName:.deviceRGB,bytesPerRow:0,bitsPerPixel:0)!
r.size=NSSize(width:w,height:h);NSGraphicsContext.saveGraphicsState();NSGraphicsContext.current=NSGraphicsContext(bitmapImageRep:r);i!.draw(in:NSRect(x:0,y:0,width:w,height:h));NSGraphicsContext.restoreGraphicsState()
try! r.representation(using:.png,properties:[:])!.write(to:URL(fileURLWithPath:a[4]));exit(0)}}}}
let d=D(); let v=WKWebView(frame:NSRect(x:0,y:0,width:w,height:h)); v.setValue(false,forKey:"drawsBackground"); v.navigationDelegate=d
let u=URL(fileURLWithPath:a[1]); v.loadFileURL(u,allowingReadAccessTo:u.deletingLastPathComponent()); app.run()
