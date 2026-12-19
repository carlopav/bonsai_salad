# Bonsai Salad — annotations tool

import bpy

from .operator import classes as _op_classes
from .ui import classes as _ui_classes

classes = _op_classes + _ui_classes
register, unregister = bpy.utils.register_classes_factory(classes)
