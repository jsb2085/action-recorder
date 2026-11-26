/**
 * Wire ActionRecorderWidget sources into the extension target and remove them
 * from the main app target (avoids duplicate @main).
 */
const fs = require("fs");
const path = require("path");
const crypto = require("crypto");

function hexId() {
  return crypto.randomBytes(12).toString("hex").toUpperCase();
}

function fixProject(projectRoot) {
  const iosRoot = path.join(projectRoot, "ios");
  if (!fs.existsSync(iosRoot)) return;

  const projects = fs
    .readdirSync(iosRoot)
    .filter((name) => name.endsWith(".xcodeproj"));
  if (!projects.length) return;

  const pbxPath = path.join(iosRoot, projects[0], "project.pbxproj");
  if (!fs.existsSync(pbxPath)) return;

  let contents = fs.readFileSync(pbxPath, "utf8");
  if (contents.includes("AR_WIDGET_SOURCES_PHASE")) {
    return;
  }

  const widgetMarkers = [
    "ActionRecorderWidgetBundle.swift in Sources",
    "ToggleRecordingIntent.swift in Sources",
    "RecordingControlWidget.swift in Sources",
    "RecordingLiveActivity.swift in Sources",
    "AppGroupStore.swift in Sources",
    "RecordingAttributes.swift in Sources",
    "RecordingManager.swift in Sources",
    "UploadManager.swift in Sources",
  ];

  // Strip widget compile entries from every Sources phase first; we'll re-add to widget.
  contents = contents.replace(
    /(isa = PBXSourcesBuildPhase;\n\t\t\tbuildActionMask = 2147483647;\n\t\t\tfiles = \(\n)([\s\S]*?)(\n\t\t\t\);)/g,
    (match, start, files, end) => {
      const kept = files
        .split("\n")
        .filter((line) => !widgetMarkers.some((m) => line.includes(m)))
        .join("\n");
      return `${start}${kept}${end}`;
    },
  );

  const targetMatch = contents.match(
    /([A-F0-9]{24}) \/\* "?ActionRecorderWidget"? \*\/ = \{\n\t\t\tisa = PBXNativeTarget;/,
  );
  if (!targetMatch) {
    console.warn("[action-recorder] ActionRecorderWidget target not found");
    fs.writeFileSync(pbxPath, contents);
    return;
  }
  const targetId = targetMatch[1];

  const productRefMatch = contents.match(
    /([A-F0-9]{24}) \/\* ActionRecorderWidget\.appex \*\//,
  );
  const productRef = productRefMatch?.[1];

  const sourceFiles = [
    ["ActionRecorderWidgetBundle.swift", "ActionRecorderWidget/ActionRecorderWidgetBundle.swift"],
    ["ToggleRecordingIntent.swift", "ActionRecorderWidget/ToggleRecordingIntent.swift"],
    ["RecordingControlWidget.swift", "ActionRecorderWidget/RecordingControlWidget.swift"],
    ["RecordingLiveActivity.swift", "ActionRecorderWidget/RecordingLiveActivity.swift"],
    ["AppGroupStore.swift", "ActionRecorderWidget/Shared/AppGroupStore.swift"],
    ["RecordingAttributes.swift", "ActionRecorderWidget/Shared/RecordingAttributes.swift"],
    ["RecordingManager.swift", "ActionRecorderWidget/Shared/RecordingManager.swift"],
    ["UploadManager.swift", "ActionRecorderWidget/Shared/UploadManager.swift"],
  ];

  const newBuildFiles = [];
  const sourceEntries = [];

  for (const [name, filePath] of sourceFiles) {
    const escapedPath = filePath.replace(/\//g, "\\/");
    let fileRefId = contents.match(
      new RegExp(
        `([A-F0-9]{24}) \\/\\* ${name.replace(/\./g, "\\.")} \\*\\/ = \\{isa = PBXFileReference;[^\\n]*path = "${escapedPath}"`,
      ),
    )?.[1];

    if (!fileRefId) {
      fileRefId = contents.match(
        new RegExp(
          `([A-F0-9]{24}) \\/\\* ${name.replace(/\./g, "\\.")} \\*\\/ = \\{isa = PBXFileReference;[^\\n]*path = "[^"]*${name.replace(/\./g, "\\.")}"`,
        ),
      )?.[1];
    }

    if (!fileRefId) {
      fileRefId = hexId();
      const fileRef = `\t\t${fileRefId} /* ${name} */ = {isa = PBXFileReference; lastKnownFileType = sourcecode.swift; name = "${name}"; path = "${filePath}"; sourceTree = "<group>"; };`;
      contents = contents.replace(
        "/* End PBXFileReference section */",
        `${fileRef}\n/* End PBXFileReference section */`,
      );
    }

    const buildId = hexId();
    newBuildFiles.push(
      `\t\t${buildId} /* ${name} in Sources */ = {isa = PBXBuildFile; fileRef = ${fileRefId} /* ${name} */; };`,
    );
    sourceEntries.push(`\t\t\t\t${buildId} /* ${name} in Sources */,`);
  }

  contents = contents.replace(
    "/* End PBXBuildFile section */",
    `${newBuildFiles.join("\n")}\n/* End PBXBuildFile section */`,
  );

  const sourcesPhaseId = hexId();
  const frameworksPhaseId = hexId();
  const resourcesPhaseId = hexId();
  const dependencyId = hexId();
  const containerProxyId = hexId();

  const phases = `
		${sourcesPhaseId} /* Sources */ = {
			isa = PBXSourcesBuildPhase;
			buildActionMask = 2147483647;
			files = (
${sourceEntries.join("\n")}
			);
			runOnlyForDeploymentPostprocessing = 0;
		};
		${frameworksPhaseId} /* Frameworks */ = {
			isa = PBXFrameworksBuildPhase;
			buildActionMask = 2147483647;
			files = (
			);
			runOnlyForDeploymentPostprocessing = 0;
		};
		${resourcesPhaseId} /* Resources */ = {
			isa = PBXResourcesBuildPhase;
			buildActionMask = 2147483647;
			files = (
			);
			runOnlyForDeploymentPostprocessing = 0;
		};
`;

  if (contents.includes("/* End PBXSourcesBuildPhase section */")) {
    contents = contents.replace(
      "/* End PBXSourcesBuildPhase section */",
      `${phases}/* End PBXSourcesBuildPhase section */`,
    );
  } else {
    contents = contents.replace(
      "/* Begin XCBuildConfiguration section */",
      `/* Begin PBXSourcesBuildPhase section */${phases}/* End PBXSourcesBuildPhase section */\n\n/* Begin XCBuildConfiguration section */`,
    );
  }

  const productLine = productRef
    ? `productReference = ${productRef} /* ActionRecorderWidget.appex */;`
    : "";

  contents = contents.replace(
    new RegExp(
      `${targetId} \\/\\* "?ActionRecorderWidget"? \\*\\/ = \\{[\\s\\S]*?dependencies = \\(\\n\\t\\t\\t\\);\\n\\t\\t\\};`,
    ),
    `${targetId} /* ActionRecorderWidget */ = {
			isa = PBXNativeTarget;
			name = ActionRecorderWidget;
			productName = ActionRecorderWidget;
			${productLine}
			productType = "com.apple.product-type.app-extension";
			buildConfigurationList = 0F383AE323454530A8E4FDEB /* Build configuration list for PBXNativeTarget "ActionRecorderWidget" */;
			buildPhases = (
				${sourcesPhaseId} /* Sources */,
				${frameworksPhaseId} /* Frameworks */,
				${resourcesPhaseId} /* Resources */,
			);
			buildRules = (
			);
			dependencies = (
			);
		};`,
  );

  // Find main app target id
  const appTargetMatch = contents.match(
    /([A-F0-9]{24}) \/\* ActionRecorder \*\/ = \{\n\t\t\tisa = PBXNativeTarget;/,
  );
  const projectObjectMatch = contents.match(
    /([A-F0-9]{24}) \/\* Project object \*\//,
  );

  if (appTargetMatch && projectObjectMatch) {
    if (!contents.includes("/* Begin PBXTargetDependency section */")) {
      const dep = `
/* Begin PBXContainerItemProxy section */
		${containerProxyId} /* PBXContainerItemProxy */ = {
			isa = PBXContainerItemProxy;
			containerPortal = ${projectObjectMatch[1]} /* Project object */;
			proxyType = 1;
			remoteGlobalIDString = ${targetId};
			remoteInfo = ActionRecorderWidget;
		};
/* End PBXContainerItemProxy section */

/* Begin PBXTargetDependency section */
		${dependencyId} /* PBXTargetDependency */ = {
			isa = PBXTargetDependency;
			target = ${targetId} /* ActionRecorderWidget */;
			targetProxy = ${containerProxyId} /* PBXContainerItemProxy */;
		};
/* End PBXTargetDependency section */
`;
      contents = contents.replace(
        "/* Begin PBXProject section */",
        `${dep}\n/* Begin PBXProject section */`,
      );
    }

    contents = contents.replace(
      new RegExp(
        `(${appTargetMatch[1]} \\/\\* ActionRecorder \\*\\/ = \\{[\\s\\S]*?dependencies = \\(\\n)(\\t\\t\\t\\);)`,
      ),
      `$1\t\t\t\t${dependencyId} /* PBXTargetDependency */,\n$2`,
    );
  }

  contents = `/* AR_WIDGET_SOURCES_PHASE */\n` + contents;
  fs.writeFileSync(pbxPath, contents);
  console.log("[action-recorder] fixed ActionRecorderWidget target wiring");
}

module.exports = { fixProject };

if (require.main === module) {
  fixProject(path.resolve(__dirname, "../../.."));
}
