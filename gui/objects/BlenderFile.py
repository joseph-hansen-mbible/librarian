from copy import deepcopy
from enum import Enum
from functools import lru_cache
from pathlib import Path


class BlenderFileStatus(Enum):
    WIP = "wip"
    SSOT = "ssot"


class BlenderFileActions(Enum):
    CHARACTER_MODEL = "Work on a character model"
    CHARACTER_RIG = "Work on a character rig"
    PROP = "Work on a prop"
    GRAYBOX = "Graybox"
    ANIMATE_GRAYBOX = "Animate characters with graybox"
    SET_WORK = "Work on a set"
    CHARACTER_MATERIALS = "Test character materials on set"
    COMPOSITE = "Composite a shot"


GRAYBOX_PHASE_ACTIONS = frozenset(
    {
        BlenderFileActions.GRAYBOX.value,
        BlenderFileActions.ANIMATE_GRAYBOX.value,
        BlenderFileActions.CHARACTER_MATERIALS.value,
        BlenderFileActions.COMPOSITE.value,
    }
)

SSOT_CHECKLISTS = {
    BlenderFileActions.CHARACTER_MODEL.value: {
        "Both object and data blocks are properly named": False,
        "Faces the -Y direction": False,
        "Has correct pivot placement": False,
        "Transforms are applied": False,
        "Geometry is manifold": False,
        "Has proper edge flow": False,
        "Mostly quads": False,
        "Topology is even": False,
        "No n-gons": False,
        "Has few poles": False,
        "No 6+ poles": False,
        "Has appropriate normal directions": False,
        "Has appropriate poly count": False,
        "Is UV-unwrapped": False,
        "Only one UV map": False,
        "No overlapping UVs per material": False,
        "Minimal UV stretch": False,
        "Model has at most two materials": False,
        "Model uses real-world scale": False,
    },
    BlenderFileActions.CHARACTER_RIG.value: {
        "Rig is properly named through ARP": False,
        "All parts of character are rigged": False,
        "Rest pose is T-Pose": False,
        "All Eye shape keys are present": False,
        "All Eyebrow shape keys are present": False,
        "All Nose & Mouth shape keys are present": False,
        "All Expression shape keys are present": False,
        "All deformations are believable": False,
        "Eyes and jawbone move correctly with bones": False,
        "All rig tests have passed": False,
        "Rig is unscaled": False,
    },
    BlenderFileActions.PROP.value: {
        "Both object and data blocks are properly named": False,
        "Faces the -Y direction": False,
        "Has correct pivot placement": False,
        "Transforms are applied": False,
        "Geometry is manifold": False,
        "Has proper edge flow": False,
        "Mostly quads": False,
        "Topology is even": False,
        "No n-gons": False,
        "Has few poles": False,
        "No 6+ poles": False,
        "Has appropriate normal directions": False,
        "Has appropriate poly count": False,
        "Is UV-unwrapped": False,
        "Only one UV map": False,
        "No overlapping UVs per material": False,
        "Minimal UV stretch": False,
        "Model has at most two materials": False,
        "Model uses real-world scale": False,
    },
    BlenderFileActions.GRAYBOX.value: {
        "Layout matches animatic": False,
        "Cameras match animatic": False,
    },
    BlenderFileActions.ANIMATE_GRAYBOX.value: {
        "Characters move believably in space": False,
        "Characters follow the animatic": False,
        "No hairs or clothes clipping": False,
        "No rigs have been scaled in any way": False,
        "All rig motion is done on the rig using c_traj": False,
        "Animation layers are baked to one layer": False,
        "Goo Physics are baked": False,
    },
    BlenderFileActions.SET_WORK.value: {
        "Set looks good": False,
        "Set includes extras as needed": False,
        "Set extras are animated": False,
        "Set extras are parented to empties": False,
        "Set is combined into minimal materials": False,
        "Set has one UV map per object": False,
        "Set has no overlapping UV islands per material": False,
    },
    BlenderFileActions.CHARACTER_MATERIALS.value: {
        "Materials look good with the set": False,
        "Materials make sense with the lighting": False,
    },
    BlenderFileActions.COMPOSITE.value: {
        "Composite matches the visual style": False,
    },
}


class ProjectResolutionError(ValueError):
    pass


def character_checklist_key(character):
    if not isinstance(character, str):
        return ""
    ignored = "!@#$':;^%*()-–=+`~’"
    sanitized = character.replace(" ", "")
    return "".join(
        character.casefold() for character in sanitized if character not in ignored
    )


def normalize_checklist_definitions(definitions=None):
    if definitions is None:
        definitions = {}
    if not isinstance(definitions, dict):
        raise ValueError("Checklist definitions must be a JSON object")

    raw_ssot = definitions.get("ssot")
    if raw_ssot is None:
        ssot = deepcopy(SSOT_CHECKLISTS)
    elif not isinstance(raw_ssot, dict):
        raise ValueError("SSOT checklists must be a JSON object")
    else:
        unknown_actions = [
            action for action in raw_ssot if action not in SSOT_CHECKLISTS
        ]
        if unknown_actions:
            raise ValueError(
                f"Unknown SSOT checklist action: {unknown_actions[0]!r}"
            )
        ssot = {}
        for action, defaults in SSOT_CHECKLISTS.items():
            checklist = raw_ssot.get(action, defaults)
            if not isinstance(checklist, dict) or any(
                not isinstance(name, str)
                or not name.strip()
                or not isinstance(checked, bool)
                for name, checked in checklist.items()
            ) or len({name.casefold() for name in checklist}) != len(checklist):
                raise ValueError(f"Checklist for {action!r} is invalid")
            ssot[action] = dict(checklist)

    raw_specific = definitions.get("specific_character", {})
    if not isinstance(raw_specific, dict):
        raise ValueError("Specific character checklists must be a JSON object")
    specific = {}
    for project_id, profiles in raw_specific.items():
        if not isinstance(project_id, str) or not project_id.strip():
            raise ValueError("Specific character checklist project ID is invalid")
        if not isinstance(profiles, dict):
            raise ValueError(
                f"Specific character checklists for {project_id!r} are invalid"
            )
        project_profiles = {}
        for key, profile in profiles.items():
            normalized_key = character_checklist_key(key)
            if not normalized_key or normalized_key in project_profiles:
                raise ValueError(
                    f"Specific character checklist name {key!r} is invalid"
                )
            if not isinstance(profile, dict):
                raise ValueError(
                    f"Specific character checklist {key!r} is invalid"
                )
            name = profile.get("name", key)
            checklist = profile.get("checklist", {})
            if (
                not isinstance(name, str)
                or not name.strip()
                or not isinstance(checklist, dict)
                or any(
                    not isinstance(item, str)
                    or not item.strip()
                    or not isinstance(checked, bool)
                    for item, checked in checklist.items()
                )
            ):
                raise ValueError(
                    f"Specific character checklist {key!r} is invalid"
                )
            if len({item.casefold() for item in checklist}) != len(checklist):
                raise ValueError(
                    f"Specific character checklist {key!r} has duplicate items"
                )
            project_profiles[normalized_key] = {
                "name": name.strip(),
                "checklist": dict(checklist),
            }
        specific[project_id] = project_profiles

    generic_rig_items = {
        item.casefold()
        for item in ssot.get(BlenderFileActions.CHARACTER_RIG.value, {})
    }
    for project_profiles in specific.values():
        for key, profile in project_profiles.items():
            duplicates = [
                item
                for item in profile["checklist"]
                if item.casefold() in generic_rig_items
            ]
            if duplicates:
                raise ValueError(
                    f"Specific character checklist {key!r} duplicates generic rig items"
                )

    return {"ssot": ssot, "specific_character": specific}


def checklist_for_action(
    action,
    character=None,
    definitions=None,
    project_id=None,
):
    definitions = normalize_checklist_definitions(definitions)
    return _checklist_from_normalized(action, character, definitions, project_id)


def _checklist_from_normalized(action, character, definitions, project_id):
    checklist = dict(definitions["ssot"][action])
    if action == BlenderFileActions.CHARACTER_RIG.value and character:
        key = character_checklist_key(character)
        project_profiles = definitions["specific_character"].get(project_id, {})
        profile = project_profiles.get(key, {})
        specific = profile.get("checklist", {})
        checklist.update(specific)
    return checklist


def project_codes(project):
    if not isinstance(project, dict):
        return set()
    structures = [project.get("structure")]
    history = project.get("change_history", [])
    if isinstance(history, list):
        for change in history:
            if isinstance(change, dict) and change.get("status") == "approved":
                structures.extend(
                    (change.get("base_structure"), change.get("proposed_structure"))
                )
    return {
        code.strip().casefold()
        for structure in structures
        if isinstance(structure, dict)
        for code in (structure.get("project_code"),)
        if isinstance(code, str) and code.strip()
    }


@lru_cache(maxsize=None)
def _resolved_path(path):
    """Like Path.resolve(), but only checks each folder on the network drive once."""
    path = Path(path).expanduser()
    if path.parent == path or path.name == "..":
        return path.resolve()
    candidate = _resolved_path(str(path.parent)) / path.name
    return candidate.resolve() if candidate.is_symlink() else candidate


def project_id_for_filepath(filepath, projects, metadata=None):
    if isinstance(metadata, dict):
        project_id = metadata.get("project_id")
        if isinstance(project_id, str) and project_id.strip():
            return project_id
    if not isinstance(projects, dict):
        return None
    filepath = _resolved_path(str(filepath))
    directory_matches = []
    for project_id, project in projects.items():
        if not isinstance(project_id, str) or not isinstance(project, dict):
            continue
        directory = project.get("directory_path")
        if not isinstance(directory, str) or not directory.strip():
            continue
        project_path = _resolved_path(directory)
        if filepath.is_relative_to(project_path):
            directory_matches.append((len(project_path.parts), project_id))
    if directory_matches:
        most_specific_length = max(length for length, _ in directory_matches)
        path_matches = [
            project_id
            for length, project_id in directory_matches
            if length == most_specific_length
        ]
    else:
        path_matches = []
    name = metadata.get("project_name") if isinstance(metadata, dict) else None
    name_matches = [
        project_id
        for project_id, project in projects.items()
        if isinstance(project_id, str)
        and isinstance(project, dict)
        and isinstance(name, str)
        and name.strip()
        and isinstance(project.get("name"), str)
        and project["name"].casefold() == name.strip().casefold()
    ]
    if path_matches and name_matches:
        matches = [project_id for project_id in path_matches if project_id in name_matches]
        if not matches:
            raise ProjectResolutionError(f"Conflicting project information for {filepath}")
    else:
        matches = path_matches or name_matches
    if not matches:
        filename_code = filepath.stem.split("_", maxsplit=1)[0].casefold()
        matches = [
            project_id
            for project_id, project in projects.items()
            if isinstance(project_id, str)
            and isinstance(project, dict)
            and filename_code
            and filename_code in project_codes(project)
        ]
    if len(matches) > 1:
        raise ProjectResolutionError(f"Could not uniquely identify the project for {filepath}")
    return matches[0] if matches else None


FILENAME_ACTIONS = {
    "CharModel": (
        BlenderFileActions.CHARACTER_MODEL.value,
        ("character",),
    ),
    "CharRig": (
        BlenderFileActions.CHARACTER_RIG.value,
        ("character",),
    ),
    "Prop": (
        BlenderFileActions.PROP.value,
        ("scene", "setting", "prop"),
    ),
    "Graybox": (
        BlenderFileActions.GRAYBOX.value,
        ("scene", "shot"),
    ),
    "AnimGraybox": (
        BlenderFileActions.ANIMATE_GRAYBOX.value,
        ("scene", "shot"),
    ),
    "Set": (
        BlenderFileActions.SET_WORK.value,
        ("scene", "setting"),
    ),
    "CharMaterials": (
        BlenderFileActions.CHARACTER_MATERIALS.value,
        ("scene", "setting"),
    ),
    "Composite": (
        BlenderFileActions.COMPOSITE.value,
        ("scene", "shot"),
    ),
}


def infer_file_metadata(
    filepath,
    checklists=None,
    project_id=None,
    projects=None,
    file_metadata=None,
    checklists_normalized=False,
):
    """Pass checklists_normalized when reusing one normalized set for many files."""
    parts = Path(filepath).stem.split("_")
    if len(parts) < 4 or not parts[0]:
        return {}
    action_definition = FILENAME_ACTIONS.get(parts[1])
    if action_definition is None:
        return {}

    action, detail_fields = action_definition
    status = parts[-2].casefold()
    version = parts[-1]
    details = parts[2:-2]
    if len(detail_fields) == 1 and details:
        details = ["_".join(details)]
    if (
        status not in {BlenderFileStatus.WIP.value, BlenderFileStatus.SSOT.value}
        or not version.isdigit()
        or len(details) != len(detail_fields)
        or any(not value for value in details)
    ):
        return {}

    metadata = {
        "project_code": parts[0],
        "action": action,
        "status": status,
        "version": version,
    }
    metadata.update(zip(detail_fields, details))
    if project_id is None:
        project_id = project_id_for_filepath(filepath, projects, file_metadata)
    if not checklists_normalized:
        checklists = normalize_checklist_definitions(checklists)
    if (
        action == BlenderFileActions.CHARACTER_RIG.value
        and project_id is None
        and projects
        and checklists["specific_character"]
    ):
        raise ProjectResolutionError(
            f"Could not identify the project for character rig {filepath}"
        )
    if project_id is not None:
        metadata["project_id"] = project_id
    metadata["checklist"] = _checklist_from_normalized(
        action, metadata.get("character"), checklists, project_id
    )
    return metadata


def reconcile_file_checklist(filepath, metadata, definitions=None, projects=None):
    inferred = infer_file_metadata(
        filepath,
        definitions,
        projects=projects,
        file_metadata=metadata,
    )
    if "checklist" not in inferred:
        return None
    existing = metadata.get("checklist", {})
    if not isinstance(existing, dict) or any(
        not isinstance(item, str) or not isinstance(checked, bool)
        for item, checked in existing.items()
    ):
        raise ValueError(f"Checklist metadata for {filepath!r} is invalid")
    return {
        item: existing.get(item, checked)
        for item, checked in inferred["checklist"].items()
    }


class BlenderFile:
    def __init__(
        self,
        project,
        action,
        scene=None,
        shot=None,
        character=None,
        setting=None,
        prop=None,
        checklists=None,
        project_id=None,
    ):
        self.project = project
        self.action = action
        self.scene = scene
        self.shot = shot
        self.character = character
        self.setting = setting
        self.prop = prop
        self.project_id = project_id
        self.version = 1
        self.status = BlenderFileStatus.WIP
        self.checklist = self.assign_correct_checklist(checklists)

    def version_code(self):
        return f"{self.version:02d}"

    def sanitize(self, text):
        text = "".join(text.split(" "))
        b = "!@#$':;^%*()-–=+`~’"
        for c in b:
            text = text.replace(c, "")
        return text

    def get_filename(self, project_code):
        if self.action == BlenderFileActions.CHARACTER_MODEL.value:
            c = self.sanitize(self.character)
            # project_CharModel_character_status_version
            self.filename = "_".join(
                [project_code, "CharModel", c, self.status.value, self.version_code()]
            )
            return self.filename
        elif self.action == BlenderFileActions.CHARACTER_RIG.value:
            c = self.sanitize(self.character)
            # project_Rig_character_status_version
            self.filename = "_".join(
                [project_code, "CharRig", c, self.status.value, self.version_code()]
            )
            return self.filename
        elif self.action == BlenderFileActions.PROP.value:
            p = [project_code, "Prop"]
            # project_Prop_level_setting_prop_status_version
            for thing in [self.scene, self.setting, self.prop]:
                p.append(self.sanitize(thing))
            p = p + [self.status.value, self.version_code()]
            self.filename = "_".join(p)
            return self.filename
        elif self.action == BlenderFileActions.GRAYBOX.value:
            p = [project_code, "Graybox"]
            for thing in [self.scene, self.shot]:
                p.append(self.sanitize(thing))
            p = p + [self.status.value, self.version_code()]
            self.filename = "_".join(p)
            return self.filename
        elif self.action == BlenderFileActions.ANIMATE_GRAYBOX.value:
            p = [project_code, "AnimGraybox"]
            for thing in [self.scene, self.shot]:
                p.append(self.sanitize(thing))
            p = p + [self.status.value, self.version_code()]
            self.filename = "_".join(p)
            return self.filename
        elif self.action == BlenderFileActions.SET_WORK.value:
            p = [project_code, "Set"]
            # project_Set_level_setting_status_version
            for thing in [self.scene, self.setting]:
                p.append(self.sanitize(thing))
            p = p + [self.status.value, self.version_code()]
            self.filename = "_".join(p)
            return self.filename
        elif self.action == BlenderFileActions.CHARACTER_MATERIALS.value:
            p = [project_code, "CharMaterials"]
            # project_CharMaterials_level_setting_status_version
            for thing in [self.scene, self.setting]:
                p.append(self.sanitize(thing))
            p = p + [self.status.value, self.version_code()]
            self.filename = "_".join(p)
            return self.filename
        elif self.action == BlenderFileActions.COMPOSITE.value:
            p = [project_code, "Composite"]
            # project_Composite_level_shot_status_version
            for thing in [self.scene, self.shot]:
                p.append(self.sanitize(thing))
            p = p + [self.status.value, self.version_code()]
            self.filename = "_".join(p)
            return self.filename

        raise ValueError(f"No filename is defined for Blender action {self.action!r}")

    def get_path(self, project_folder, project_code):
        filename = self.get_filename(project_code)
        if not isinstance(filename, str) or not filename.strip():
            raise ValueError(
                f"No filename is defined for Blender action {self.action!r}"
            )

        filename_path = Path(filename)
        if filename_path.name != filename:
            raise ValueError("Blender filenames must not contain a directory path")
        if filename_path.suffix.lower() != ".blend":
            filename_path = filename_path.with_suffix(".blend")

        file_path = Path(project_folder).expanduser()
        if self.scene:
            file_path /= f"Scene {self.scene}"
        return file_path / filename_path

    def assign_correct_checklist(self, checklists=None):
        self.checklist = checklist_for_action(
            self.action,
            self.character,
            checklists,
            project_id=self.project_id,
        )
        return self.checklist
