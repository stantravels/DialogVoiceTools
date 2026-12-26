"""Validate face donors and sample mouth poses for dialog audio."""
import json
import math
import re
from collections import Counter
from pathlib import Path

import unreal

from . import log, paths, progress
from .lip_cues import FPS, _ease

LIPS = ("jt_rib_high_ribbon_04", "jt_rib_high_ribbon_05", "jt_rib_low_ribbon_04",
        "jt_rib_low_ribbon_05", "jt_rib_low_ribbon_01", "jt_rib_low_ribbon_08")
SIGNATURE = "DVT.LipSync.Input"
REQUIRED_TRACKS = {*LIPS, "head", "jaw"}


def _mouth_bone(name):
    return any(part in name.lower() for part in ("jaw", "chin", "under_cheek", "tongue", "jt_rib_", "_line_", "throat_"))


def _mouth_curve(name):
    return any(part in name.lower() for part in ("jaw", "lip", "mouth", "shape", "purse", "sticky", "chin", "smile",
                                                 "pucker", "tongue"))


def _curves(clip):
    return set(map(str, unreal.AnimationLibrary.get_animation_curve_names(clip, unreal.RawCurveTrackTypes.RCT_FLOAT)))


def _sample_expression(frames, names, curves, track_names, poses, values, feature):
    """Pick a bilateral donor pose using the named expression channels."""
    lib = unreal.AnimationLibrary
    channels = sorted(n for n in curves if feature in n.lower())
    sides = [[n for n in channels if re.search(r"_" + side + r"(?:0|_|$)", n.lower())]
             for side in ("l", "r")]
    if not all(sides):
        return None
    indices = [i for i, name in enumerate(names) if feature in name.lower()]
    tracks = [names[i] for i in indices]
    best = None
    for clip, samples in frames:
        progress.checkpoint()
        if not set(tracks).issubset(track_names[clip.get_path_name()]):
            continue
        if not set(channels).issubset(_curves(clip)):
            continue
        for _, _, at in samples[::3]:
            strength = min(max(abs(lib.get_float_value_at_time(clip, n, at) - values["X"][n])
                               for n in side) for side in sides)
            if strength > 0.05 and (best is None or strength > best[0]):
                best = strength, clip, at
    if best is None:
        return None
    _, clip, at = best
    pose = poses["X"].copy()
    if tracks:
        transforms = lib.get_bone_poses_for_time(clip, tracks, at, False)
        if len(transforms) != len(tracks):
            return None
        for index, transform in zip(indices, transforms):
            pose[index] = transform
    poses[feature] = pose
    values[feature] = {n: lib.get_float_value_at_time(clip, n, at) for n in channels}
    return clip.get_path_name(), at


def _expression_keys(times, duration, feature):
    keys = []
    for at in times:
        fade = _ease(min(at / 0.22, (duration - at) / 0.32))
        amount = 0.65 * fade if feature == "smile" else 0.32 * fade * _ease((0.95 - at) / 0.55)
        keys.append({"X": 1.0 - amount, feature: amount})
    return keys


def _blink_window(clip, times, curves):
    """Find a brief bilateral closure with open eyes on both sides."""
    read = unreal.AnimationLibrary.get_float_value_at_time
    sides = {side: [n for n in curves if re.search(r"blink_" + side + r"(?:0|_|$)", n.lower())]
             for side in ("l", "r")}
    if not all(sides.values()):
        return None
    strength = [min(max(abs(read(clip, name, at)) for name in names)
                    for names in sides.values()) for at in times]
    best = None
    for i in range(4, len(times) - 5):
        peak = strength[i]
        if peak < 0.35 or peak < max(strength[i-1:i+2]):
            continue
        if max(strength[i-4], strength[i+5]) > peak * 0.2:
            continue
        if best is None or peak > best[0]:
            best = (peak, times[i])
    return best


def _sample_blink(frames, names, curves, track_names, poses, values):
    blink_curves = sorted(n for n in curves if "blink" in n.lower())
    indices = [i for i, n in enumerate(names) if "blink" in n.lower()]
    if not blink_curves:
        return None
    best = None
    for clip, samples in frames:
        progress.checkpoint()
        if not all(names[i] in track_names[clip.get_path_name()] for i in indices):
            continue
        if not set(blink_curves).issubset(_curves(clip)):
            continue
        window = _blink_window(clip, [at for _, _, at in samples], blink_curves)
        if window and (best is None or window[0] > best[0]):
            best = (*window, clip)
    if best is None:
        return None
    _, center, clip = best
    lib = unreal.AnimationLibrary
    tracks = [names[i] for i in indices]
    for frame in range(-10, 14):
        key = f"blink{frame}"
        at = center + frame / FPS
        poses[key] = poses["X"].copy()
        if tracks:
            transforms = lib.get_bone_poses_for_time(clip, tracks, at, False)
            for index, transform in zip(indices, transforms):
                poses[key][index] = transform
        values[key] = {n: lib.get_float_value_at_time(clip, n, at) for n in blink_curves}
    return clip.get_path_name(), center


def _blink_keys(times, package):
    """Keep short lines still and vary the first blink deterministically by phrase."""
    keys = [{"X": 1.0}] * len(times)
    if len(times) < FPS * 1.5:
        return keys
    seed = sum(i * ord(c) for i, c in enumerate(package, 1))
    center = min(int(FPS * (0.8 + (seed % 80) / 100)), len(times) - 32)
    while center + 30 < len(times):
        for offset in range(-10, 14):
            keys[center + offset] = {f"blink{offset}": 1.0}
        center += FPS * 3 + seed % FPS
    return keys


def _skeleton(clip):
    skeleton = clip.get_editor_property("skeleton")
    return skeleton.get_path_name() if skeleton else None


def _distance(a, b):
    return math.dist((a.x, a.y, a.z), (b.x, b.y, b.z))


def _lip_offset(ext, pose):
    head = ext.get_bone_pose(pose, "head", unreal.AnimPoseSpaces.WORLD)
    points = [head.inverse_transform_location(
        ext.get_bone_pose(pose, bone, unreal.AnimPoseSpaces.WORLD).translation
    ) for bone in LIPS]
    gap = tuple((getattr(points[2], axis) + getattr(points[3], axis)
                 - getattr(points[0], axis) - getattr(points[1], axis)) / 2 for axis in "xyz")
    return gap, _distance(points[4], points[5])


def settings_path(mod, sid):
    return paths.mod_dir(mod) / "DialogVoiceTools" / sid / "lip-donors.json"


def _asset_path(reference):
    if not isinstance(reference, str):
        raise ValueError("Use a Content Browser asset path or Copy Reference")
    reference = reference.strip()
    if reference.endswith("'") and "'" in reference:
        reference = reference.split("'", 1)[1][:-1]
    if not reference.startswith("/"):
        raise ValueError("Invalid Content Browser asset path: " + reference)
    return reference


def _donor_set(config):
    if not isinstance(config, dict) or set(config) - {"head_mesh", "clips"}:
        raise ValueError("Expected head_mesh and optional clips")
    head = _asset_path(config["head_mesh"])
    clips = config.get("clips", [])
    if not isinstance(clips, list):
        raise ValueError("clips must be a list of Unreal asset paths")
    return head, [_asset_path(path) for path in clips]


def read_settings(mod, sid, speakers):
    file = settings_path(mod, sid)
    if not file.exists():
        return {}
    try:
        config = json.loads(file.read_text(encoding="utf-8-sig"))
        if isinstance(config, dict) and set(config) == {"speakers"}:
            return {name: _donor_set(data) for name, data in config["speakers"].items()}
        if len(speakers) != 1:
            raise ValueError("Legacy donor set has no speaker SID. Back up and move lip-donors.json "
                             "out of this folder, then use Configure Lip Sync Donors.")
        return {speakers[0]: _donor_set(config)}
    except (OSError, KeyError, ValueError, AttributeError) as exc:
        raise RuntimeError(f"Invalid lip donor settings {file}: {exc}") from exc


def _automatic_paths(speaker):
    name = re.sub(r"_\d+$", "", speaker.lower())
    registry = unreal.AssetRegistryHelpers.get_asset_registry()
    criteria = unreal.ARFilter(class_paths=[unreal.TopLevelAssetPath("/Script/Engine", "AnimSequence")])
    paths = [str(asset.package_name) for asset in registry.get_assets(criteria)
             if str(asset.asset_name).lower().startswith(("as_fac_en_" + name + "_", "as_fac_ua_" + name + "_"))
             and str(asset.package_name).startswith("/Game/")]
    paths.sort(key=lambda p: ("/Hubs/" not in p, "AS_FAC_EN_" not in p, p))
    return paths[:16]


def _load_donors(speaker, head_path, manual_paths):
    head_skeleton = None
    if head_path:
        head = unreal.load_asset(head_path)
        if not isinstance(head, unreal.SkeletalMesh):
            raise RuntimeError("head_mesh must point to a SkeletalMesh: " + head_path)
        head_skeleton = _skeleton(head)
        if head_skeleton is None:
            raise RuntimeError("Selected head has no Skeleton: " + head_path)
        log.info("Head mesh: %s | Skeleton: %s" % (head.get_path_name(), head_skeleton))

    accepted, rejected = {}, []
    for path in manual_paths or _automatic_paths(speaker):
        progress.checkpoint()
        clip = unreal.load_asset(path)
        if not isinstance(clip, unreal.AnimSequence):
            rejected.append(f"{path}: expected an AnimSequence")
            continue
        skeleton = _skeleton(clip)
        if skeleton is None or (head_skeleton is not None and skeleton != head_skeleton):
            reason = f"Skeleton {skeleton} does not match head Skeleton {head_skeleton}" if head_skeleton else "no Skeleton"
            rejected.append(f"{path}: {reason}")
            continue
        if unreal.AnimationLibrary.get_animation_notify_event_names(clip):
            rejected.append(f"{path}: contains animation notifies")
            continue
        tracks = set(map(str, unreal.AnimationLibrary.get_animation_track_names(clip)))
        missing = REQUIRED_TRACKS - tracks
        if missing:
            rejected.append(f"{path}: missing mouth tracks {', '.join(sorted(missing))}")
            continue
        if float(clip.get_editor_property("sequence_length")) <= 1 / 24:
            rejected.append(f"{path}: clip is too short to sample")
            continue
        accepted[clip.get_path_name()] = (clip, skeleton, tracks)
    if not accepted or (manual_paths and rejected):
        for reason in rejected:
            log.error(reason)
        details = "\n" + "\n".join(rejected) if rejected else ""
        raise RuntimeError("No usable donor set for " + speaker + details)
    skeleton = head_skeleton or Counter(item[1] for item in accepted.values()).most_common(1)[0][0]
    return [(clip, tracks) for clip, source_skeleton, tracks in accepted.values() if source_skeleton == skeleton]


def palette(speaker, mod, sid, donor_settings, *, laugh=False):
    head, manual = donor_settings
    try:
        clips = _load_donors(speaker, head, manual)
    except RuntimeError as exc:
        if not manual:
            raise RuntimeError(
                f"{exc}\nUse Dialog Voice Tools: Configure Lip Sync Donors.\n"
                f"Donor settings: {settings_path(mod, sid)}"
            ) from exc
        raise
    if not head:
        log.info("Automatic donors for %s. Specify head_mesh in %s to check the NPC head Skeleton."
                 % (speaker, settings_path(mod, sid)))
    elif manual:
        log.info("Manual donors for %s: %d clips." % (speaker, len(clips)))
    frames = []
    track_names = {clip.get_path_name(): tracks for clip, tracks in clips}
    options = unreal.AnimPoseEvaluationOptions()
    ext = unreal.AnimPoseExtensions
    with progress.scope(len(clips), "Sampling facial poses"):
        for index, (clip, _) in enumerate(clips, 1):
            progress.step(f"Sampling donor {index}/{len(clips)}")
            clip_frames = []
            length = float(clip.get_editor_property("sequence_length"))
            for frame in range(1, math.ceil(length * 24)):
                if frame % 24 == 0:
                    progress.checkpoint()
                at = frame / 24
                pose = ext.get_anim_pose_at_time(clip, at, options)
                gap, width = _lip_offset(ext, pose)
                clip_frames.append((gap, width, at))
            frames.append((clip, clip_frames))
    gaps = [gap for _, clip_frames in frames for gap, _, _ in clip_frames]
    if not gaps:
        raise RuntimeError("No facial samples with lip and jaw tracks for " + speaker)
    # Use the direction of the most open samples, so a lower lip just behind the upper lip
    # does not count as an open mouth.
    largest = sorted(gaps, key=lambda gap: math.hypot(*gap))
    axis = tuple(sum(parts) for parts in zip(*largest[-max(1, len(largest) // 5):]))
    norm = math.hypot(*axis)
    if norm <= 1e-8:
        raise RuntimeError("Cannot determine mouth opening direction for " + speaker)
    axis = tuple(component / norm for component in axis)
    samples = []
    for clip, clip_frames in frames:
        openings = [sum(a * b for a, b in zip(gap, axis)) for gap, _, _ in clip_frames]
        for i, (_, width, at) in enumerate(clip_frames):
            neighbors = openings[max(0, i-1):i+2]
            stability = max(neighbors) - min(neighbors)
            samples.append((openings[i], width, stability, clip, at))
    samples.sort(key=lambda sample: sample[0])
    low, high = (samples[int((len(samples) - 1) * q)][0] for q in (0.03, 0.97))
    if high - low < 0.12:
        raise RuntimeError("Donor clips have insufficient mouth motion for " + speaker)
    widths = sorted(sample[1] for sample in samples)
    narrow, wide = (widths[int((len(widths) - 1) * q)] for q in (0.18, 0.82))
    picks = {}
    for shape, opening, width in (("X", .025, .5), ("A", .00, .5), ("B", .075, .58), ("C", .44, .72),
                                  ("D", .94, .65), ("E", .60, .18), ("F", .26, .06), ("G", .21, .38)):
        target_gap = low + opening * (high - low)
        target_width = narrow + width * (wide - narrow)
        _, _, _, clip, at = min(samples, key=lambda x: abs(x[0] - target_gap)
                                + (0.10 if shape in "XAB" else 0.26) * abs(x[1] - target_width)
                                + 0.15 * x[2])
        picks[shape] = (clip, at)
    source = picks["X"][0]
    names = list(map(str, unreal.AnimationLibrary.get_animation_track_names(source)))
    lib = unreal.AnimationLibrary
    curves = _curves(source)
    poses, values = {}, {}
    mouth_tracks = {name for name in names if _mouth_bone(name)}
    for shape, (clip, at) in picks.items():
        missing = mouth_tracks - track_names[clip.get_path_name()]
        if missing:
            raise RuntimeError("Incompatible mouth tracks in %s: %s" % (clip.get_path_name(), ", ".join(sorted(missing))))
        present = _curves(clip)
        poses[shape] = list(lib.get_bone_poses_for_time(clip, names, at, False))
        if len(poses[shape]) != len(names):
            raise RuntimeError("Incomplete pose on " + clip.get_path_name())
        values[shape] = {curve: lib.get_float_value_at_time(clip, curve, at) if curve in present else 0.0
                         for curve in curves}
    fingerprint = [(shape, clip.get_path_name(), at) for shape, (clip, at) in picks.items()]
    blink = _sample_blink(frames, names, curves, track_names, poses, values)
    if blink:
        fingerprint.append(("blink-v1", *blink))
        log.info("Blink donor for %s: %s at %.3f s" % (speaker, *blink))
    else:
        log.info("No usable blink for %s. Using the idle eye pose." % speaker)
    if laugh:
        for feature in ("smile", "browsraise"):
            donor = _sample_expression(frames, names, curves, track_names, poses, values, feature)
            if donor:
                log.info("Laugh %s donor for %s: %s at %.3f s" % (feature, speaker, *donor))
            else:
                log.info("No usable laugh %s for %s." % (feature, speaker))
    log.summary("Donors for %s: %d clips (%s), %d sampled poses.\n%s" % (
        speaker, len(clips), "manual" if manual else "automatic", len(samples),
        "NPC head Skeleton verified." if head else "Donor Skeleton consistency verified. NPC head mesh not specified.",
    ))
    return source, names, poses, values, fingerprint


def _vector(transforms, prop, weights):
    return unreal.Vector(*(sum(getattr(getattr(transforms[shape], prop), axis) * weight
                                for shape, weight in weights.items()) for axis in "xyz"))


def _rotation(transforms, weights):
    reference = transforms["X"].rotation
    axes = "xyzw"
    total = [0.0] * 4
    for shape, weight in weights.items():
        quat = transforms[shape].rotation
        sign = -1 if sum(getattr(quat, axis) * getattr(reference, axis) for axis in axes) < 0 else 1
        for i, axis in enumerate(axes):
            total[i] += getattr(quat, axis) * weight * sign
    length = math.sqrt(sum(x * x for x in total))
    return unreal.Quat(*(x / length for x in total))


def is_generated(clip):
    marker = unreal.EditorAssetLibrary.get_metadata_tag(clip, SIGNATURE)
    return bool(re.fullmatch(r"[a-f0-9]{64}", marker or ""))


def existing_clip(package, signature, face, duration, dirty):
    if not unreal.EditorAssetLibrary.does_asset_exist(package):
        return None, True
    clip = unreal.load_asset(package)
    if not isinstance(clip, unreal.AnimSequence):
        raise RuntimeError("Existing asset is not an AnimSequence: " + package)
    marker = unreal.EditorAssetLibrary.get_metadata_tag(clip, SIGNATURE)
    if not re.fullmatch(r"[a-f0-9]{64}", marker or ""):
        raise RuntimeError("Existing animation was not generated by Dialog Voice Tools: " + package)
    if package in dirty:
        raise RuntimeError("Save or revert the existing animation first: " + package)
    if (_skeleton(clip) != _skeleton(face[0])
            or set(map(str, unreal.AnimationLibrary.get_animation_track_names(clip))) != set(face[1])):
        raise RuntimeError("Existing animation has incompatible skeleton or bone tracks: " + package)
    duration_matches = abs(float(clip.get_editor_property("sequence_length")) - duration) <= 1 / FPS + .001
    return clip, marker != signature or not duration_matches


def write_keys(clip, face, duration, times, weights, *, laugh=False):
    _, names, poses, values, _ = face
    controller = clip.get_editor_property("controller")
    existing_curves = _curves(clip)
    idle = [{"X": 1.0}] * len(times)
    blink = _blink_keys(times, clip.get_path_name()) if "blink0" in poses else idle
    expressions = {feature: _expression_keys(times, duration, feature)
                   for feature in ("smile", "browsraise") if laugh and feature in poses}

    def channel_keys(name, mouth):
        lower = name.lower()
        if "blink" in lower:
            return blink
        for feature, keys in expressions.items():
            if feature in lower:
                return keys
        return weights if mouth else idle

    controller.open_bracket("Dialog Voice Tools lip sync", False)
    try:
        clip.set_editor_property("rate_scale", 1.0)
        controller.set_frame_rate(unreal.FrameRate(numerator=FPS, denominator=1), False)
        controller.set_number_of_frames(unreal.FrameNumber(value=len(times) - 1), False)
        for index, name in enumerate(names):
            keys = channel_keys(name, _mouth_bone(name))
            transforms = {shape: transform[index] for shape, transform in poses.items()}
            if not controller.set_bone_track_keys(name, [_vector(transforms, "translation", w) for w in keys],
                                                  [_rotation(transforms, w) for w in keys],
                                                  [_vector(transforms, "scale3d", w) for w in keys], False):
                raise RuntimeError("Failed bone track " + name)
        for name in sorted(existing_curves | values["X"].keys()):
            ident = unreal.AnimationCurveIdentifier()
            ident.set_curve_identifier(name, unreal.RawCurveTrackTypes.RCT_FLOAT)
            if name not in existing_curves:
                controller.add_curve(ident, 0, False)
            keys = channel_keys(name, _mouth_curve(name))
            raw = [unreal.RichCurveKey(time=at, value=sum(values[shape].get(name, 0.0) * weight for shape, weight in w.items()),
                                       interp_mode=unreal.RichCurveInterpMode.RCIM_LINEAR)
                   for at, w in zip(times, keys)]
            if not controller.set_curve_keys(ident, raw, False):
                raise RuntimeError("Failed facial curve " + name)
    finally:
        controller.close_bracket(False)
    if abs(float(clip.get_editor_property("sequence_length")) - duration) > 1 / FPS + .001:
        raise RuntimeError("Animation/WAV duration mismatch: " + clip.get_path_name())


def _verify_recovery(package, previous_signature, backup):
    """Check the saved package and the freshly loaded asset independently of the reload flag."""
    if not backup:
        return "No backup is available for comparison."
    mod, relative = package.lstrip("/").split("/", 1)
    file = (paths.mod_dir(mod) / "Content" / relative).with_suffix(".uasset")
    for suffix in (".uasset", ".uexp", ".ubulk"):
        current = file.with_suffix(suffix)
        saved = Path(backup) / current.name
        if suffix != ".uasset" and not saved.exists() and not current.exists():
            continue
        if not saved.is_file() or not current.is_file() or saved.read_bytes() != current.read_bytes():
            return "The saved package differs from the backup or a file is missing."
    restored = unreal.load_asset(package)
    if not isinstance(restored, unreal.AnimSequence) or restored.get_path_name().split(".")[0] != package:
        return "The animation could not be loaded."
    if not previous_signature or unreal.EditorAssetLibrary.get_metadata_tag(restored, SIGNATURE) != previous_signature:
        return "The previous clip signature could not be verified."
    dirty = unreal.EditorLoadingAndSavingUtils.get_dirty_content_packages()
    if any(item.get_path_name() == package for item in dirty):
        return "The editor still shows unsaved changes."
    return None


def _recovery_message(package, clip, previous_signature, backup):
    try:
        reloaded, error = unreal.EditorLoadingAndSavingUtils.reload_packages(
            [clip.get_outermost()], unreal.ReloadPackagesInteractionMode.ASSUME_POSITIVE)
        status = "Zone Kit reloaded the clip." if reloaded else "Zone Kit did not confirm the reload."
        if error:
            log.warning(f"Reload response for {package}: {error}")
            status = "Zone Kit did not confirm the reload."
        problem = _verify_recovery(package, previous_signature, backup)
    except Exception as exc:
        problem = f"Reload or verification failed: {exc}"
    if problem:
        return f"Recovery could not be verified. {problem}\nBackup: {backup or 'unavailable'}"
    return (f"{status} The saved file and clip signature are unchanged, "
            f"and the editor shows no unsaved changes.\nYou can retry Build Lip Sync. Backup: {backup}")


def build(package, signature, face, duration, times, weights, clip=None, *, laugh=False, backup=None,
          label=None):
    assets = unreal.EditorAssetLibrary
    created = clip is None
    if created:
        if assets.does_asset_exist(package):
            raise RuntimeError("Animation appeared during build: " + package)
        clip = assets.duplicate_loaded_asset(face[0], package)
    if not isinstance(clip, unreal.AnimSequence) or clip.get_path_name().split(".")[0] != package:
        raise RuntimeError("Cannot open facial animation for build: " + package)
    previous_signature = None if created else assets.get_metadata_tag(clip, SIGNATURE)
    operation = "write animation keys"
    try:
        write_keys(clip, face, duration, times, weights, laugh=laugh)
        operation = "set the clip signature"
        assets.set_metadata_tag(clip, SIGNATURE, signature)
        operation = "save the clip"
        if not assets.save_loaded_asset(clip, False):
            raise RuntimeError("Cannot save " + package)
    except Exception as exc:
        if created:
            if assets.find_package_referencers_for_asset(package, True) or not assets.delete_loaded_asset(clip):
                raise RuntimeError(f"Cannot clean up unfinished clip {package}: {exc}") from exc
        else:
            recovery = _recovery_message(package, clip, previous_signature, backup)
            raise RuntimeError(f"Failed to {operation} for {label or package}: {exc}\n{recovery}") from exc
        raise
    return clip
