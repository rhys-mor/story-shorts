"""Helpers for scripts that run inside Blender (`story-shorts blender run`, `story-shorts clay`).

These modules import bpy, so import them only from Blender. `story-shorts blender run` puts the package on
Blender's sys.path, so a script can `from story_shorts.blender_lib import scene`.
"""
