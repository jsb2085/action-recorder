const {
  withDangerousMod,
  withInfoPlist,
  withEntitlementsPlist,
  withXcodeProject,
} = require("@expo/config-plugins");
const fs = require("fs");
const path = require("path");
const crypto = require("crypto");
const { fixProject } = require("./fixWidgetTarget");

const APP_GROUP = "group.com.jacobbartholomew.actionrecorder";
const WIDGET_NAME = "ActionRecorderWidget";

function copyDir(src, dest) {
  fs.mkdirSync(dest, { recursive: true });
  for (const entry of fs.readdirSync(src, { withFileTypes: true })) {
    const from = path.join(src, entry.name);
    const to = path.join(dest, entry.name);
    if (entry.isDirectory()) copyDir(from, to);
    else fs.copyFileSync(from, to);
  }
}

function plistFromObject(obj) {
  const escape = (s) =>
    String(s)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;");
  const render = (value, indent = "") => {
    if (typeof value === "string")
      return `${indent}<string>${escape(value)}</string>`;
    if (typeof value === "boolean")
      return `${indent}<${value ? "true" : "false"}/>`;
    if (Array.isArray(value)) {
      const body = value.map((v) => render(v, indent + "  ")).join("\n");
      return `${indent}<array>\n${body}\n${indent}</array>`;
    }
    if (value && typeof value === "object") {
      const body = Object.entries(value)
        .map(
          ([k, v]) =>
            `${indent}  <key>${escape(k)}</key>\n${render(v, indent + "  ")}`,
        )
        .join("\n");
      return `${indent}<dict>\n${body}\n${indent}</dict>`;
    }
    return `${indent}<string>${escape(value)}</string>`;
  };
  return `<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
${render(obj)}
</plist>
`;
}

function withPlist(config) {
  return withInfoPlist(config, (cfg) => {
    cfg.modResults.NSMicrophoneUsageDescription =
      cfg.modResults.NSMicrophoneUsageDescription ||
      "Action Recorder needs the microphone to capture voice notes.";
    cfg.modResults.NSLocalNetworkUsageDescription =
      cfg.modResults.NSLocalNetworkUsageDescription ||
      "Action Recorder talks to the backend running on your computer on the local network.";
    cfg.modResults.NSAppTransportSecurity = {
      ...(cfg.modResults.NSAppTransportSecurity || {}),
      NSAllowsLocalNetworking: true,
      NSAllowsArbitraryLoads: true,
    };
    cfg.modResults.UIBackgroundModes = Array.from(
      new Set([
        ...(cfg.modResults.UIBackgroundModes || []),
        "audio",
        "processing",
      ]),
    );
    cfg.modResults.NSSupportsLiveActivities = true;
    return cfg;
  });
}

function withAppGroup(config) {
  return withEntitlementsPlist(config, (cfg) => {
    const groups = new Set(
      cfg.modResults["com.apple.security.application-groups"] || [],
    );
    groups.add(APP_GROUP);
    cfg.modResults["com.apple.security.application-groups"] = Array.from(groups);
    return cfg;
  });
}

function withWidgetFiles(config) {
  return withDangerousMod(config, [
    "ios",
    async (cfg) => {
      const projectRoot = cfg.modRequest.projectRoot;
      const iosRoot = path.join(projectRoot, "ios");
      const moduleRoot = path.join(
        projectRoot,
        "modules",
        "action-recorder",
        "ios",
      );
      const widgetDest = path.join(iosRoot, WIDGET_NAME);
      fs.mkdirSync(widgetDest, { recursive: true });

      copyDir(path.join(moduleRoot, "Shared"), path.join(widgetDest, "Shared"));
      fs.copyFileSync(
        path.join(moduleRoot, "ToggleRecordingIntent.swift"),
        path.join(widgetDest, "ToggleRecordingIntent.swift"),
      );
      for (const file of [
        "RecordingControlWidget.swift",
        "RecordingLiveActivity.swift",
        "ActionRecorderWidgetBundle.swift",
      ]) {
        fs.copyFileSync(
          path.join(moduleRoot, "Widget", file),
          path.join(widgetDest, file),
        );
      }

      fs.writeFileSync(
        path.join(widgetDest, "Info.plist"),
        `<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleDevelopmentRegion</key>
  <string>$(DEVELOPMENT_LANGUAGE)</string>
  <key>CFBundleDisplayName</key>
  <string>Action Recorder</string>
  <key>CFBundleExecutable</key>
  <string>$(EXECUTABLE_NAME)</string>
  <key>CFBundleIdentifier</key>
  <string>$(PRODUCT_BUNDLE_IDENTIFIER)</string>
  <key>CFBundleInfoDictionaryVersion</key>
  <string>6.0</string>
  <key>CFBundleName</key>
  <string>$(PRODUCT_NAME)</string>
  <key>CFBundlePackageType</key>
  <string>$(PRODUCT_BUNDLE_PACKAGE_TYPE)</string>
  <key>CFBundleShortVersionString</key>
  <string>$(MARKETING_VERSION)</string>
  <key>CFBundleVersion</key>
  <string>$(CURRENT_PROJECT_VERSION)</string>
  <key>NSExtension</key>
  <dict>
    <key>NSExtensionPointIdentifier</key>
    <string>com.apple.widgetkit-extension</string>
  </dict>
  <key>NSSupportsLiveActivities</key>
  <true/>
</dict>
</plist>
`,
      );
      fs.writeFileSync(
        path.join(widgetDest, `${WIDGET_NAME}.entitlements`),
        plistFromObject({
          "com.apple.security.application-groups": [APP_GROUP],
        }),
      );

      // Fix Xcode wiring after the project file exists.
      try {
        fixProject(projectRoot);
      } catch (err) {
        console.warn("[action-recorder] widget target fix deferred:", err);
      }
      return cfg;
    },
  ]);
}

function hexId() {
  return crypto.randomBytes(12).toString("hex").toUpperCase();
}

function withWidgetTarget(config) {
  return withXcodeProject(config, (cfg) => {
    const project = cfg.modResults;
    const targetName = WIDGET_NAME;
    const bundleId = `${cfg.ios?.bundleIdentifier || "com.jacobbartholomew.actionrecorder"}.widget`;

    if (!project.pbxTargetByName(targetName) && typeof project.addTarget === "function") {
      project.addTarget(targetName, "app_extension", targetName, bundleId);

      const configurations = project.pbxXCBuildConfigurationSection();
      for (const key of Object.keys(configurations)) {
        const item = configurations[key];
        if (
          typeof item === "object" &&
          item.buildSettings &&
          item.buildSettings.PRODUCT_NAME === `"${targetName}"`
        ) {
          item.buildSettings.INFOPLIST_FILE = `${targetName}/Info.plist`;
          item.buildSettings.CODE_SIGN_ENTITLEMENTS = `${targetName}/${targetName}.entitlements`;
          item.buildSettings.SWIFT_VERSION = "5.0";
          item.buildSettings.TARGETED_DEVICE_FAMILY = `"1,2"`;
          item.buildSettings.IPHONEOS_DEPLOYMENT_TARGET = "18.0";
          item.buildSettings.GENERATE_INFOPLIST_FILE = "NO";
          item.buildSettings.PRODUCT_BUNDLE_IDENTIFIER = bundleId;
          item.buildSettings.SKIP_INSTALL = "YES";
          item.buildSettings.LD_RUNPATH_SEARCH_PATHS =
            '"$(inherited) @executable_path/Frameworks @executable_path/../../Frameworks"';
        }
      }
    }

    // Ensure we don't leave a dangling unused helper.
    void hexId;
    return cfg;
  });
}

function withActionRecorder(config) {
  config = withPlist(config);
  config = withAppGroup(config);
  config = withWidgetTarget(config);
  config = withWidgetFiles(config);
  return config;
}

module.exports = withActionRecorder;
