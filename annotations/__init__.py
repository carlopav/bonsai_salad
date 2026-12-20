# Bonsai Salad — annotations tool

import bpy

from .operator import classes as _op_classes
from .ui import AnnotationsProperties, classes as _ui_classes

classes = _op_classes + _ui_classes
class_register, class_unregister = bpy.utils.register_classes_factory(classes)


def register():
    class_register()
    bpy.types.Scene.bonsai_salad_annotations = bpy.props.PointerProperty(type=AnnotationsProperties)


def unregister():
    class_unregister()
    try:
        del bpy.types.Scene.bonsai_salad_annotations
    except Exception:
        pass
