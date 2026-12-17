import SwiftUI
import WatchKit
import Foundation

struct Ribbon: View {
    let active: Bool
    @Environment(\.scenePhase) var phase
    @Environment(\.isLuminanceReduced) var dim
    @Environment(\.accessibilityReduceMotion) var reduce
    var body: some View {
        TimelineView(.animation(minimumInterval:1.0/24,paused:dim || reduce || phase != .active)) { time in
            Canvas { ctx,size in
                let t = reduce || dim ? 0.3 : time.date.timeIntervalSinceReferenceDate.truncatingRemainder(dividingBy:3600)
                let a = (1-cos(t*1.15))/2
                let spin = t*0.82
                let extent = min(size.width*0.465,size.height*1.07)
                let wave = active ? 1.0 : 0.62
                for index in 0..<30 {
                    var path=Path()
                    let phi=Double(index)*2.0*Double.pi/30 + spin
                    let depth=cos(phi)
                    for point in 0...76 {
                        let u=Double(point)/38-1
                        let env=pow(max(0,1-u*u),1.25)
                        let y1=sin(u*Double.pi*1.40+0.43*sin(t)) * (0.53+0.40*cos(phi))
                        let y2=sin(u*Double.pi*2.30+phi+spin)*0.64
                        let z=env*sin(phi+u*2.5)
                        let p=1.0/(1.0-0.14*z)
                        let w=extent*(0.94-0.25*pow(a,3))
                        let x=w*(u+0.12*env*cos(phi+u*3.5))*p
                        let y=size.height*0.43*env*wave*((1-a)*y1+a*y2+0.19*sin(phi+u*5))*p
                        let position=CGPoint(x:size.width/2+x,y:size.height/2-y)
                        if point==0 {path.move(to:position)}else{path.addLine(to:position)}
                    }
                    let front=(depth+1)/2
                    ctx.stroke(path,with:.color(Color(red:1,green:0.15+0.21*front,blue:0.1+0.15*front).opacity(0.24+0.62*front)),lineWidth:0.37+0.49*front)
                }
            }
        }
    }
}

@main struct JarvisWatch:App {
    @StateObject private var mic=Recording()
    @Environment(\.scenePhase) var phase
    var body:some Scene {
        WindowGroup {
            VStack(spacing:2){
                Text("Jarvis").font(.headline).frame(maxWidth:.infinity,alignment:.leading).padding(.horizontal,10)
                Button(action:mic.toggle){
                    VStack(spacing:0){
                        Ribbon(active:mic.since != nil).frame(maxHeight:83)
                        HStack(spacing:7){
                            Image(systemName:mic.since == nil ? "mic.fill":"stop.fill").foregroundStyle(.red)
                            if let start=mic.since { Text(start,style:.timer).monospacedDigit().fixedSize() }
                            else { Text(mic.busy ? "准备中":"开始录音") }
                        }.font(.system(size:16,weight:.semibold))
                    }.contentShape(Rectangle())
                }
                .buttonStyle(.plain).handGestureShortcut(.primaryAction, isEnabled:!mic.busy && phase == .active)
                .disabled(mic.busy).accessibilityLabel(mic.since==nil ? "开始录音":"停止并同步")
                Group {
                    if mic.since != nil {
                        TimelineView(.periodic(from:.now,by:2)) { time in
                            let fresh=mic.lastReceipt.map{time.date.timeIntervalSince($0)<8} ?? false
                            Text(fresh ? "iPhone 已收 · 互点停止" : "本地录音 · 等待回执")
                        }
                    } else { Text(mic.status) }
                }.font(.system(size:12)).foregroundStyle(.secondary)
                 .lineLimit(2).minimumScaleFactor(0.85).multilineTextAlignment(.center).padding(.top,6)
            }.padding(.horizontal,4).onChange(of:phase){_,state in
                if state == .active {WatchQueue.shared.submit()}
            }
        }
    }
}
