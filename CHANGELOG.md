# Dialog Voice Tools changelog

## 1.1.0

- Choose English, Ukrainian, or both from the menu in Check Dialog, Build Voiceover, and Build Lip Sync.
- Use **Skip unvoiced lines** to build while recording is still in progress. The plugin lists skipped lines and languages and preserves existing bindings. Strict validation remains the default.
- Repeat checks and builds are faster thanks to a Wwise project cache. The Output Log now shows how long each validation step takes.
- Build lip sync for multiple NPCs in one dialog. Each speaker can use automatic donor selection or a custom set of clips.
- Added blinking for lines lasting at least 1.5 seconds when a suitable donor clip is available.
- Laughter cues now ignore surrounding punctuation and symbols. If a line contains words or digits outside the cues, the plugin processes it as speech.
- Added a sustained smile and a brief eyebrow lift during laughter when the donor clips support these expressions.
- Result windows now show counts by language and distinguish clips processed in the current run from total bindings in the table.
- Added the MIT license for the plugin code.
- Updated the English, Ukrainian and Russian guides with WAV formats, cleanup steps and backup instructions for upgrades.
- Fixed nonbreaking spaces in TextTool, mixed speech and sound cues, and nested CFG blocks with reference keys.
- WAV support now includes 8-, 16-, 24- and 32-bit PCM and 32- and 64-bit IEEE float, including extensible headers. Fixed-duration SoundBank mismatches trigger a warning.
- Preserved all saved languages during cleanup and enabled rebuilding an empty Voiceover table.
- Handled soft hyphens and zero-width characters in TextTool.
- Partial lip sync builds can skip missing text and failed speech analysis. Failed clip writes now trigger recovery.
- After a failed clip update, the plugin checks the backup, signature and editor state before suggesting a retry.
- Added confirmation for replacing bindings, backups for edited tables, and **Clean Up Deleted Phrases**.

## 1.0.0

- Initial public release.
