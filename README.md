# Dialog Voice Tools

Dialog Voice Tools is a Windows editor plugin for the **S.T.A.L.K.E.R. 2 Zone Kit**. It links imported Wwise events to custom dialog lines and generates NPC lip sync using Rhubarb Lip Sync and poses sampled from facial animation clips.

[English changelog](CHANGELOG.md) · [MIT license](LICENSE)

## What you can do

- Check a saved dialog against Wwise events, imported assets, and source WAV files.
- Build voiceover bindings and facial animations separately for English, Ukrainian, or both.
- Use automatic donor selection or choose clips for each speaking NPC.
- Generate blinks and laughter expressions when suitable donor poses are available.
- Skip missing recordings during development and keep existing bindings.

## Installation

The workflow was tested with Zone Kit on Unreal Engine 5.5.4 and Wwise 2024.1.10. The plugin reads a saved Wwise project with Wwise Authoring closed.

**Before upgrading, copy `Saved` outside the plugin folder.** Deleting the old `DialogVoiceTools` folder also deletes the table and clip backups in `Saved/dvt/`. Restore `Saved` after installing the new version.

1. Close Zone Kit. Copy the plugin folder into `Stalker2/Plugins/` so that the descriptor is at `Stalker2/Plugins/DialogVoiceTools/DialogVoiceTools.uplugin`.
2. If you installed from source, follow the [Rhubarb setup instructions](ThirdParty/rhubarb/README.md) for lip sync. The Windows release archive includes Rhubarb and its resources.
3. Start Zone Kit. Look for `DVT:` in **Output Log** and right-click a single **Dialog Blueprint** in the Content Browser.

Players can use the packaged mod without installing the editor plugin.

## Quick start

Prepare the dialog in Zone Kit, save its TextTool entries, and assign each speaker. In Wwise, name each Play event after the exact **Phrase SID**, including the generated suffix. For example, use `SidorJokes_Main_Joke01_000` without the `sid_phrase_` text prefix.

Each event needs one direct Sound target with a source WAV for each language you plan to use. Generate the SoundBanks and import the events into the mod through **Reconcile**.

1. Run **Check Dialog** and select the languages to verify. The default is English.
2. Run **Build Voiceover** to save one event binding per phrase, including Skif’s lines.
3. Run **Check Lip Sync Donors**. If needed, use **Configure Lip Sync Donors** to supply a head mesh and clips for each speaker. Confirm every form to save the settings.
4. Run **Build Lip Sync** to create localized NPC animations and populate the FaceAnimation table. Both build commands default to English and Ukrainian.

For lip sync, use mono or stereo PCM WAV (8, 16, 24 or 32 bits) or IEEE float WAV (32 or 64 bits), including WAVE_FORMAT_EXTENSIBLE. For a line such as `[laughs] Good one, stalker`, the plugin sends only the spoken text to Rhubarb. Standalone laughter cues such as `[laughs]!` use the laughter profile.

Enable **Skip unvoiced lines** while recording is in progress. Lip sync can skip missing text or failed speech analysis for individual recordings. For the final check, turn it off and select every language you intend to ship. Duplicate events, invalid targets, and unreadable WAV files still block the build. When fixed-duration SoundBank metadata is available, a difference of more than 50 ms from the WAV triggers a warning.

The plugin asks before replacing conflicting bindings. **Clean Up Deleted Phrases** offers separate confirmations for removing obsolete bindings and unused generated clips. Save the dialog and stop PIE first. Backups are stored in `Saved/dvt/<mod>/<dialog>/` inside the plugin.

## Limitations

The plugin requires a prepared Wwise project and imported events. Wwise authoring, SoundBank generation, and audio recording happen separately. Lip sync requires compatible facial donors for each speaking NPC. Configure gestures, head movement, and other emotional states in Zone Kit. The plugin generates no facial animation for Skif.

## Running tests

From the repository root, run the Python unit tests without launching Zone Kit.

```console
python -m unittest discover -s Tests -p "test_*.py"
```

The tests cover dialog checks, speech cues, donor selection, and result dialogs. To verify playback, test the packaged mod or use Play In Editor.

## License

Dialog Voice Tools is released under the [MIT license](LICENSE) by **stantravels**. Rhubarb Lip Sync and its bundled resources have their own licensing terms. See the [Rhubarb setup notes](ThirdParty/rhubarb/README.md).
