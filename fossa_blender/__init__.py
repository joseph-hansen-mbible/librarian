"""Blender-side integration package."""

bl_info = {
    "name": "Fossa Metadata Connector",
    "author": "Fossa",
    "version": (0, 2, 0),
    "blender": (3, 6, 0),
    "category": "System",
}


def register():
    from .blender_side import register as register_addon

    register_addon()


def unregister():
    from .blender_side import unregister as unregister_addon

    unregister_addon()
