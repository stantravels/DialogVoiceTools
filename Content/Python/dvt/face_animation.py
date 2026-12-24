"""Validate face donors and sample mouth poses for dialog audio."""
import json
import math
import re
from collections import Counter

import unreal

from . import log, paths, progress
from .lip_cues import FPS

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


def _settings(mod, sid):
    file = settings_path(mod, sid)
    if not file.exists():
        return None, []
    try:
        config = json.loads(file.read_text(encoding="utf-8-sig"))
        if not isinstance(config, dict) or set(config) - {"head_mesh", "clips"}:
            raise ValueError("Expected a JSON object with head_mesh and optional clips")
        head = _asset_path(config["head_mesh"])
        clips = config.get("clips", [])
        if not isinstance(clips, list):
            raise ValueError("clips must be a list of Unreal asset paths")
        return head, [_asset_path(path) for path in clips]
    except (OSError, KeyError, ValueError) as exc:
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


def palette(speaker, mod, sid, donor_settings=None):
    head, manual = _settings(mod, sid) if donor_settings is None else donor_settings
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


def existing_clip(package, signature, face, duration, dirty):
    if not unreal.EditorAssetLibrary.does_asset_exist(package):
        return None, True
    clip = unreal.load_asset(package)
    if not isinstance(clip, unreal.AnimSequence):
        raise RuntimeError("Existing asset is not an AnimSequence: " + package)
    marker = unreal.EditorAssetLibrary.get_metadata_tag(clip, SIGNATURE)
    if not re.fullmatch(r"[a-f0-9]{64}", marker):
        raise RuntimeError("Existing animation was not generated by Dialog Voice Tools: " + package)
    if package in dirty:
        raise RuntimeError("Save or revert the existing animation first: " + package)
    if (_skeleton(clip) != _skeleton(face[0])
            or set(map(str, unreal.AnimationLibrary.get_animation_track_names(clip))) != set(face[1])):
        raise RuntimeError("Existing animation has incompatible skeleton or bone tracks: " + package)
    duration_matches = abs(float(clip.get_editor_property("sequence_length")) - duration) <= 1 / FPS + .001
    return clip, marker != signature or not duration_matches


def write_keys(clip, face, duration, times, weights):
    _, names, poses, values, _ = face
    controller = clip.get_editor_property("controller")
    existing_curves = _curves(clip)
    idle = [{"X": 1.0}] * len(times)
    controller.open_bracket("Dialog Voice Tools lip sync", False)
    try:
        clip.set_editor_property("rate_scale", 1.0)
        controller.set_frame_rate(unreal.FrameRate(numerator=FPS, denominator=1), False)
        controller.set_number_of_frames(unreal.FrameNumber(value=len(times) - 1), False)
        for index, name in enumerate(names):
            keys = weights if _mouth_bone(name) else idle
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
            keys = weights if _mouth_curve(name) else idle
            raw = [unreal.RichCurveKey(time=at, value=sum(values[shape].get(name, 0.0) * weight for shape, weight in w.items()),
                                       interp_mode=unreal.RichCurveInterpMode.RCIM_LINEAR)
                   for at, w in zip(times, keys)]
            if not controller.set_curve_keys(ident, raw, False):
                raise RuntimeError("Failed facial curve " + name)
    finally:
        controller.close_bracket(False)
    if abs(float(clip.get_editor_property("sequence_length")) - duration) > 1 / FPS + .001:
        raise RuntimeError("Animation/WAV duration mismatch: " + clip.get_path_name())


def build(package, signature, face, duration, times, weights, clip=None):
    if clip is None:
        clip = unreal.EditorAssetLibrary.duplicate_loaded_asset(face[0], package)
    if not isinstance(clip, unreal.AnimSequence) or clip.get_path_name().split(".")[0] != package:
        raise RuntimeError("Cannot open facial animation for build: " + package)
    write_keys(clip, face, duration, times, weights)
    unreal.EditorAssetLibrary.set_metadata_tag(clip, SIGNATURE, signature)
    if not unreal.EditorAssetLibrary.save_loaded_asset(clip, False):
        raise RuntimeError("Cannot save " + package)
    return clip
