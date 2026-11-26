# action-recorder native module

Expo module + config plugin that adds:

- Swift recorder (`AVAudioRecorder`) exposed to JS
- Live Activity while recording
- Control Center / Action Button toggle (`AudioRecordingIntent`)
- Background upload to the PC backend via App Group settings

After `npx expo prebuild`, the plugin copies widget sources into `ios/ActionRecorderWidget` and wires the extension target.
