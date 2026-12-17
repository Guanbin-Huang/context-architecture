# Optional targets on a freshly assembled local copy only. No signing material.
require 'xcodeproj'
require 'fileutils'
root = File.realpath(ARGV.fetch(0))
flags = ARGV.drop(1)
abort 'Choose --share and/or --watch' if flags.empty? || !(flags - %w[--share --watch]).empty?
Dir.chdir(File.join(root,'app','ios'))
src = File.join(root,'apple')
bundle = File.read('Flutter/Signing.local.xcconfig')[/^LR_BUNDLE_ID\s*=\s*([a-zA-Z0-9.-]+)/,1]
abort 'Missing local bundle' unless bundle
pr = Xcodeproj::Project.open('Runner.xcodeproj')
main = pr.targets.find{|t| t.name == 'Runner'}
abort 'Use a freshly assembled copy' if pr.targets.any?{|t| ['JarvisShare','JarvisWatch'].include? t.name}
delegate = File.read('Runner/AppDelegate.swift')
recorder = File.read('Runner/Recorder.swift')
launch = []
login = []
def add_source(proj, target, group, source)
  path = File.join(group, File.basename(source))
  FileUtils.mkdir_p(group)
  FileUtils.cp(source, path)
  g = proj.main_group.find_subpath(group) || proj.main_group.new_group(group,group)
  target.add_file_references([g.new_file(File.basename(path))])
end
def embed(main, target, phase, destination, folder)
  main.add_dependency(target)
  cp = main.new_copy_files_build_phase(phase)
  cp.dst_subfolder_spec=destination
  cp.dst_path=folder
  cp.add_file_reference(target.product_reference)
  thin=main.build_phases.find{|p| p.display_name=='Thin Binary'}
  main.build_phases.move(cp,main.build_phases.index(thin)) if thin
end
common={'PRODUCT_NAME'=>'$(TARGET_NAME)','SWIFT_VERSION'=>'5.0','CODE_SIGN_STYLE'=>'Automatic','SKIP_INSTALL'=>'YES',
        'MARKETING_VERSION'=>'1.6.38','CURRENT_PROJECT_VERSION'=>'96'}
if flags.include?('--share')
  add_source(pr,main,'Runner',File.join(src,'AppleBridge.swift'))
  launch << 'AppleBridge.shared.configure()'
  login << 'AppleBridge.shared.updateLogin()'
  ext=pr.new_target(:app_extension,'JarvisShare',:ios,'17.0')
  %w[ActionViewController.swift Screenshot.swift].each{|f|add_source(pr,ext,'JarvisShare',File.join(src,'share',f))}
  %w[Info.plist JarvisShare.entitlements].each{|f| FileUtils.cp(File.join(src,'share',f),'JarvisShare/')}
  ext.build_configurations.each do |c|
    c.build_settings.merge!(common.merge({'PRODUCT_BUNDLE_IDENTIFIER'=>bundle+'.share',
      'APPLICATION_EXTENSION_API_ONLY'=>'YES','INFOPLIST_FILE'=>'JarvisShare/Info.plist',
      'CODE_SIGN_ENTITLEMENTS'=>'JarvisShare/JarvisShare.entitlements'}))
  end
  embed(main,ext,'Embed App Extensions','13','')
end
if flags.include?('--watch')
  watch=pr.new_target(:application,'JarvisWatch',:watchos,'11.0')
  %w[Jarvis.swift Recover.swift Queue.swift Recording.swift].each{|f| add_source(pr,watch,'JarvisWatch',File.join(src,'watch',f))}
  FileUtils.cp(File.join(src,'watch','Info.plist'),'JarvisWatch/')
  add_source(pr,main,'Runner',File.join(src,'watch','PhoneInbox.swift'))
  watch.build_configurations.each do |c|
    c.build_settings.merge!(common.merge({'PRODUCT_BUNDLE_IDENTIFIER'=>bundle+'.watchkitapp',
      'SDKROOT'=>'watchos','SUPPORTED_PLATFORMS'=>'watchos watchsimulator',
      'WATCHOS_DEPLOYMENT_TARGET'=>'11.0','TARGETED_DEVICE_FAMILY'=>'4','INFOPLIST_FILE'=>'JarvisWatch/Info.plist'}))
  end
  embed(main,watch,'Embed Watch Content','16','$(CONTENTS_FOLDER_PATH)/Watch')
  launch << 'PhoneInbox.shared.start()'
  login << 'PhoneInbox.shared.pump()'
  callback = <<~SWIFT
    override func application(_ app: UIApplication, handleEventsForBackgroundURLSession identifier: String, completionHandler: @escaping () -> Void) {
      guard identifier == PhoneInbox.backgroundID else {
        super.application(app, handleEventsForBackgroundURLSession: identifier, completionHandler: completionHandler)
        return
      }
      PhoneInbox.shared.didFinish = completionHandler
      PhoneInbox.shared.pump()
    }
  SWIFT
  delegate.sub!('  func didInitializeImplicitFlutterEngine',callback+"\n  func didInitializeImplicitFlutterEngine") or abort 'AppDelegate callback missing'
end
delegate.sub!('Recorder.launch()', "Recorder.launch()\n    "+launch.join("\n    ")) or abort 'launch hook missing'
recorder.sub!(/^ +for k in \["server", "token"\].*$/){|line| line+"\n        DispatchQueue.main.async { "+login.join('; ')+" }"} or abort 'login hook missing'
File.write('Runner/AppDelegate.swift',delegate)
File.write('Runner/Recorder.swift',recorder)
pr.save
puts 'Targets attached. Use your own signing team in Xcode.'
