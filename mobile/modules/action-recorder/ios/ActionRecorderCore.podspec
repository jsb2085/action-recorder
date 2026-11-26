Pod::Spec.new do |s|
  s.name           = 'ActionRecorderCore'
  s.version        = '0.1.0'
  s.summary        = 'Action Button audio recording for Action Recorder'
  s.description    = 'Native recording, Live Activity, and upload helpers'
  s.license        = 'MIT'
  s.author         = 'Action Recorder'
  s.homepage       = 'https://github.com/local/action-recorder'
  s.platforms      = { :ios => '18.0' }
  s.source         = { :git => '' }
  s.static_framework = true
  s.swift_version  = '5.9'

  s.dependency 'ExpoModulesCore'

  s.pod_target_xcconfig = {
    'DEFINES_MODULE' => 'YES',
    'SWIFT_COMPILATION_MODE' => 'wholemodule'
  }

  s.source_files = '**/*.{h,m,mm,swift}'
  s.exclude_files = 'Widget/**/*'

  s.frameworks = 'AVFoundation', 'ActivityKit', 'AppIntents', 'WidgetKit'
end
