from __future__ import annotations
print("Success")

from maya import cmds, mel
import traceback
import sys
import json
import re
import itertools
import enum

from . import attrUtils
from .treeViewOrderingManager import TreeViewOrderingManager
from .mayaUtils import undoable, pause_shape_editor, disable_viewport_update, timed
from .container import Container
from .blendshape import Blendshape, Weight
from .skinCluster import SkinCluster
from ..logic.shape import Shape
from ..logic.shapeList import ShapeList
from ..logic.network import Network
from ..logic.splitData import (
    SplitData,
    build_split_data,
    compute_split_weight_values,
    NO_SPLIT_GROUP,
    NO_SPLIT_WEIGHT,
)
from ..logic import utilities
from ..mmtools.blendshape_transfer_tools import (
    WeightsTransferMethod,
    sample_mirrored_weight_maps,
    transfer_blendshape_weight_maps,
)
from . import mayaUtils
from . import blendshapeHUD
from . import hudManager
from contextlib import contextmanager
from dataclasses import dataclass, field


from ..env import ENVIRONMENT
import os
import time
import numpy as np
import maya.OpenMayaUI as omui
try:
    from PySide2 import QtWidgets
    from shiboken2 import wrapInstance
except ImportError:
    from shiboken6 import wrapInstance
    from PySide6 import QtWidgets





# ATTR



VERBOSE = False
TIMED = False
# Legacy split settings attribute: it stored a split map display order that the
# split process never read. It is deleted from old scenes on split attribute sync.
_LEGACY_SPLIT_MAPS_ORDER_ATTR = "splitMapsOrder"


class ShapeImportCancelled(RuntimeError):
    """Raised when the user cancels a shape import or split operation.

    Carries how far the operation progressed so callers can report a partial
    result (for example cancellation after 5 of 10 shapes).
    """

    def __init__(self, message: str, processed: int = 0, total: int = 0):
        super().__init__(message)
        self.processed = processed
        self.total = total


@dataclass
class SplitWeightHead:
    """
    The split weight head created by BlueSteelEditor.create_split_weight_head.

    Attributes:
        mesh (str): The duplicated base mesh holding the split deformation.
        blendshape (Blendshape): The blendshape of the head mesh.
        weights (dict): {split weight name: Weight} targets of the blendshape.
    """
    mesh: str
    blendshape: Blendshape
    weights: dict = field(default_factory=dict)


class SplitSession(object):
    """
    Holds the Maya-side state of a split bake session.

    Created by BlueSteelEditor._split_session once per split run. The source
    shape target is connected to the split weight head targets, then each split
    weight is activated (only one target at 1.0) and the head mesh is baked into
    the destination editor.

    Attributes:
        editor (BlueSteelEditor): The source editor.
        head (SplitWeightHead): The split weight head.
        active_weight (str): The currently active split weight.
    """

    def __init__(self, editor: BlueSteelEditor, head: SplitWeightHead):
        self.editor = editor
        self.head = head
        self.active_weight = None

    def connect_shape(self, shape_name: str, split_weights: list) -> None:
        """
        Connects the source blendshape target of a shape to the given split
        weight head targets.
        Parameters:
            shape_name (str): The name of the shape to connect.
            split_weights (list): The split weights the shape needs.
        Returns:
            None
        Example:
            >>> session.connect_shape("browUp", ["side_L", "side_R"])
        """
        source_blendshape = self.editor.blendshape
        shape_weight = source_blendshape.get_weight_by_name(shape_name)
        if not shape_weight:
            raise ValueError(f"Shape {shape_name} does not exist")
        for split_weight in split_weights:
            head_weight = self.head.weights[split_weight]
            source_blendshape.connect_target_to_blendshape_target(input_target_index=shape_weight.id,
                                                                  output_blendshape_name=self.head.blendshape.name,
                                                                  output_target_index=head_weight.id)

    def apply_split_weight(self, split_weight: str) -> None:
        """
        Activates a split weight: its head target is set to 1.0 and the
        previously active one to 0.0.
        Parameters:
            split_weight (str): The split weight to activate.
        Returns:
            None
        Example:
            >>> session.apply_split_weight("side_L")
        """
        if split_weight == self.active_weight:
            return
        if self.active_weight is not None:
            self.head.blendshape.set_weight_value(self.head.weights[self.active_weight], 0.0)
        self.head.blendshape.set_weight_value(self.head.weights[split_weight], 1.0)
        self.active_weight = split_weight

    def commit_pose(self,
                    pose_name: str,
                    destination_editor: BlueSteelEditor,
                    invert_shape: bool = False) -> None:
        """
        Commits the current split pose to the destination editor and bakes the
        split deformation into the committed target. If `invert_shape` is True, the
        split deformation is inverted before baking.
        Parameters:
            pose_name (str): The name of the split pose to commit.
            destination_editor (BlueSteelEditor): The destination editor instance.
            invert_shape (bool): Whether to invert the split deformation before baking it.
        Returns:
            None
        Example:
            >>> session.commit_pose("browUpL", split_editor)
        """
        destination_blendshape = destination_editor.blendshape
        committed_shape = destination_editor.commit_shape(shape_name=pose_name,
                                                          mesh=destination_editor.base_mesh,
                                                          invert_shape=invert_shape)
        if committed_shape is None:
            return
        committed_weight_id = getattr(committed_shape, "weight_id", None)
        if committed_weight_id is None:
            committed_weight = destination_blendshape.get_weight_by_name(committed_shape)
            if not committed_weight:
                raise ValueError(f"Committed shape '{pose_name}' does not have a "
                                 "corresponding weight in the destination editor blendshape.")
            committed_weight_id = committed_weight.id
        # connecting and disconnecting bakes the current split deformation into the target
        destination_blendshape.connect_mesh_to_target(committed_weight_id, self.head.mesh)
        destination_blendshape.disconnect_mesh_from_target(committed_weight_id)


class BlueSteelEditor(object):
    def __init__(self, container, separator=ENVIRONMENT.SEPARATOR):
        if not cmds.objExists(container):
            raise ValueError(f"Container '{container}' does not exist.")
        self.network = None
        # debug network
        self.network_rebuild_count = 0
        self.dga_nodes_supported = ENVIRONMENT.DGA_NODES_SUPPORTED
        self.container = Container(container)
        
        if self.dga_nodes_supported == False:
            self._delete_dga_heat_maps_node_network()
            self._delete_heat_map_blendshape()
            print("DGA nodes are not supported in this Maya version. Heat map visualization will be disabled.")


        # we need to check if inverShape plugin is loaded
        if cmds.pluginInfo("invertShape", query=True, loaded=True) is False:
            cmds.loadPlugin("invertShape")
        self.skin_cluster = None

        self.separator = separator
        self.blendshape = None
        self.split_blendshape = None
        self.work_blendshape = None
        self.heat_map_blendshape = None
        self.deformers_node_states = {}

        self.face_ctrl_needs_reordering = False
        self._stored_pose = {}

        # getting the blendshape nodes
        if self.main_blendshape_name:
            self.blendshape = Blendshape(self.main_blendshape_name)
        else:
            raise ValueError(f"Editor '{container}' does not have a main blendshape linked.")
        
        if self.split_blendshape_name:
            self.split_blendshape = Blendshape(self.split_blendshape_name)
        else:
            raise ValueError(f"Editor '{container}' does not have a split blendshape linked.")
        if self.work_blendshape_name:
            self.work_blendshape = Blendshape(self.work_blendshape_name)
        else:
            raise ValueError(f"Editor '{container}' does not have a work blendshape linked.")
        if self.node_network_container is None:
            raise ValueError(f"Editor '{container}' does not have a node network container linked.")
        if self.split_attr_grp is None:
            raise ValueError(f"Editor '{container}' does not have a split attribute group linked.")
        # we need to check if the blendshape nodes have still a parent directory in the shapeEditorManager
        self.shape_editor_manager = "shapeEditorManager"
        if not cmds.objExists(self.shape_editor_manager):
            raise ValueError(f"shapeEditorManager node does not exist in the scene.")
        self.copied_weight_map_values = None
        # Clean up in case the scene was saved with display heat maps.
        if not self._are_blendshapes_ordered():
            # we need to prompt if the user wants to reorder the blendshapes in the deformation history to fix the heat map visualization. This is necessary because the heat map setup relies on the main blendshape being above the work blendshape in the deformation history.
            result = cmds.confirmDialog(title="Reorder Blendshapes",
                                        message="The blendshapes are not ordered correctly. Do you want to reorder them?",
                                        button=["Yes", "No"],
                                        defaultButton="Yes",
                                        cancelButton="No",
                                        dismissString="No")
            if result == "Yes":
                self.reorder_blendshapes_deformation_history()
        # setting up the network
        self.build_network()
        self.sync_up_muted_shapes()
        self.hud_on = hudManager.hud_exists(self.blendshape.name)
        self.hud_uses_plugin = hudManager.plugin_hud_exists()
        if not self.hud_on:
            # HUDs hidden by a previous session (crash) are restored.
            hudManager.recover_stale_hidden_huds()
        self._sync_up_split_maps_attributes()
        self.setup_face_ctrl_sorting_attribute()
        self.setup_work_shape_sorting_attribute()
        # custom coloring for the shapes
        self._add_custom_shapes_color_attribute()
        # make sure the split map edit mesh is hidden when the editor is initialized
        self.switch_visibility_to_split_map_edit_mesh(False)
        self._get_skin_cluster()
        self._ensure_split_shape_name_item_in_groups()
        # fix the face control keyability
        attrUtils.fix_attribute_keyability(self.face_ctrl)
        # make sure the existing workshapes are converted to the new format
        self.convert_work_shapes_to_new_format()

    #-----------------------------
    # SkinCluster Setup
    #-----------------------------
    def _get_skin_cluster(self):
        """
        Get the skinCluster node connected to the base mesh.
        Returns:
            str: The name of the skinCluster node, or None if not found
        """
        base_mesh = self.base_mesh
        if not base_mesh:
            raise ValueError("Base mesh not found in the editor.")
        try:
            skin_cluster = SkinCluster.from_mesh(base_mesh)
        except RuntimeError as e:
            self.skin_cluster = None
            print(f"Warning: {e}")
        else:
            self.skin_cluster = skin_cluster
    #-----------------------------
    # HUD SETUP
    #-----------------------------
    def toggle_hud_display(self, state: bool, list_combos: bool = True):
        """
        Show or hide the shapes HUD for the Blue Steel rig.

        When shown, native Maya HUDs that would overlap the shapes HUD are
        hidden temporarily; they are restored when the HUD is turned off.
        The Viewport 2.0 ``bsShapesHUD`` plugin is used when available (movable,
        scalable, visible in playblasts), otherwise native HUD blocks.

        Parameters:
            state (bool): True to show the HUD, False to hide it.
            list_combos (bool): Whether combination-driven weights are listed.
        """
        if state:
            if self.blendshape is None:
                return
            self.hud_uses_plugin = hudManager.show(self.blendshape.name, list_combos=list_combos)
            self.hud_on = True

        else:
            hudManager.hide(restore=True)
            self.hud_on = False
            self.hud_uses_plugin = False

    #-----------------------------
    # Heat map setup creation
    #-----------------------------
    
    def display_heat_maps(self, display: bool):
        """
        Display or hide the heat map visualization by connecting or disconnecting the heat map blendshape to the dga node network.
        Parameters:
            display (bool): Whether to display the heat map visualization or not
        """
        if not self.dga_nodes_supported:
            print("DGA nodes not supported in this Maya version. Heat map visualization is not available.")
            return
        if display:
            self._create_heat_map_blendshape()
            self._create_dga_heat_maps_node_network()

        else:
            self._delete_dga_heat_maps_node_network()
            self._delete_heat_map_blendshape()
            base_shape = self.blendshape.get_base()
            if base_shape:
                cmds.setAttr(f"{base_shape[0]}.displayColors", 0)
                cmds.setAttr(f"{base_shape[0]}.materialBlend", 0)

    def set_heat_map_target(self, blendshape_name: str, target_name: str):
        """
        Sets the heat map visualization for a specific target by connecting it to the heat map blendshape.
        Parameters:
            blendshape_name (str): The name of the blendshape that contains the target to visualize
            target_name (str): The name of the target to visualize in the heat map
        """
        if not self.dga_nodes_supported:
            return
        self._connect_target_to_heat_map_blendshape(blendshape_name, target_name)

    def clear_heat_map_target(self):
        """
        Clear the heat map visualization by disconnecting the current target from the heat map blendshape.
        """
        if not self.dga_nodes_supported:
            return
        if self.heat_map_blendshape is None:
            return
        self._disconnect_heat_map_blendshape_target()

    def _delete_heat_map_blendshape(self):
        blend_name = self.heat_map_blendshape_name
        heat_mesh_name = self.heat_map_mesh
        if blend_name and cmds.objExists(blend_name):
            #print(f"Deleting heat map blendshape '{self.heat_map_blendshape_name}' and mesh '{heat_mesh_name}'.")
            cmds.delete(blend_name)
            self.heat_map_blendshape = None
        if self.heat_map_mesh:
            if cmds.objExists(heat_mesh_name):
                #print(f"Deleting heat map mesh '{heat_mesh_name}'.")
                cmds.delete(heat_mesh_name)

    def _disconnect_heat_map_blendshape_target(self):
        if self.heat_map_blendshape is None:
            return
        weight = self.heat_map_blendshape.get_weight_by_name("heatMapTarget")
        if weight is None:
            return
        self.heat_map_blendshape.disconnect_mesh_from_target(weight.id)
        self.heat_map_blendshape.disconnect_target_from_blendshape_target(weight.id)
        self.heat_map_blendshape.reset_target(weight.id)

    def _connect_target_to_heat_map_blendshape(self,
                                            blendshape_name: str,
                                            target_name: str):
        """
        Connect a target in self.blendshape to the heatMapTarget in the heat map blendshape so that 
        it drives the heat map visualization when the target weight is changed.
        parameters:
            blendshape_name (str): The name of the blendshape in self.blendshapes to connect to the heat map blendshape
            target_name (str): The name of the target in self.blendshape to connect to the heat map blendshape
        """
        blendshape = self.blendshapes.get(blendshape_name)
        if blendshape is None:
            raise ValueError(f"Blendshape '{blendshape_name}' not found.")
        if self.heat_map_blendshape is None:
            raise ValueError("Heat map blendshape not found.")
        target_weight = blendshape.get_weight_by_name(target_name)
        if target_weight is None:
            raise ValueError(f"Target '{target_name}' not found in main blendshape.")
        # making  sure there is no mesh connected to the heat map target weight
        # before connecting it to the target weight  
        heat_map_target_weight = self.heat_map_blendshape.get_weight_by_name("heatMapTarget")
        if heat_map_target_weight is None:
            heat_map_target_weight = self.heat_map_blendshape.add_target("heatMapTarget")
        # disconnecting any connected geometry to the heat map target group.
        self.heat_map_blendshape.disconnect_mesh_from_target(heat_map_target_weight.id)
        # we need to connect the target weight to the heat map target weight
        input_weight_id = target_weight.id
        output_weight_id = heat_map_target_weight.id
        output_blendshape_name = self.heat_map_blendshape.name
        blendshape.connect_target_to_blendshape_target(input_target_index=input_weight_id,
                                                        output_blendshape_name=output_blendshape_name,
                                                        output_target_index=output_weight_id)

    def reoreder_face_ctrl_attributes(self, attributes_list: list[str]|None = None):
        """Reorder the face control attributes in the channel box based on a given attribute list.
        if the attribute list is not provided, the method should use a default alphabetical ordering.
        """
        attributes = cmds.listAttr(self.face_ctrl, ud=True) or []
        if attributes_list is None:
            attributes_list = sorted(attributes)
        # we need to store the input and output connections for each attribute before reordering them
        for attr in attributes:
            self.container.unbind_attribute(f"{self.face_ctrl}.{attr}")
        for attr in attributes_list:
            if attr not in attributes:
                continue
            self.container.bind_attribute(f"{self.face_ctrl}.{attr}")
        self.face_ctrl_needs_reordering = False



    def reorder_blendshapes_deformation_history(self):
        """
        Reorder the blendshapes in the deformers history of the base mesh so that the main blendshape is above the work blendshape.
        This is necessary for the heat map visualization to work correctly since it relies on the main blendshape to drive the heat map target weight.
        """
        if self._are_blendshapes_ordered():
            return
        shape = cmds.listRelatives(self.base_mesh, shapes=True, fullPath=True)[0]
        deformers = self.get_deformers()
        if self.work_blendshape_name not in deformers or self.main_blendshape_name not in deformers:
            raise ValueError("Work blendshape or main blendshape not found in the deformers history.")
        cmds.reorderDeformers(self.main_blendshape_name, self.work_blendshape_name, shape)

    def _are_blendshapes_ordered(self):
        """Check if the blendshapes are in the correct order in the deformers history."""
        deformers = self.get_deformers()
        if self.work_blendshape_name not in deformers or self.main_blendshape_name not in deformers:
            raise ValueError("Work blendshape or main blendshape not found in the deformers history.")
        work_blendshape_index = deformers.index(self.work_blendshape_name)
        main_blendshape_index = deformers.index(self.main_blendshape_name)
        if main_blendshape_index > work_blendshape_index:
            return False
        return True
    
    def get_deformers(self):
        """Get the deformers in the history of the base mesh in the order they are applied."""
        shapes = cmds.listRelatives(self.base_mesh, shapes=True, fullPath=True) or None
        if shapes is None:
            raise ValueError(f"Base mesh '{self.base_mesh}' does not have any shapes.")
        shape = shapes[0]
        history = cmds.listHistory(shape, pruneDagObjects=True) or []
        deformers = []
        scene_deformers = cmds.listNodeTypes('deformer')
        for node in history:
            if cmds.nodeType(node) in scene_deformers:
                deformers.append(node)
        
        return deformers

    def _delete_dga_heat_maps_node_network(self):
        """
        Delete the nodes for the heat map setup.
        """
        if self.dga_delta:
            if cmds.objExists(self.dga_delta):
                node = self.dga_delta
                mayaUtils.disconnect_node(node)
                cmds.delete(node)

        if self.dga_visualizer:
            input_connection = cmds.listConnections(f"{self.dga_visualizer}.ig", source=True, destination=False, plugs=True) or []
            output_connection = cmds.listConnections(f"{self.dga_visualizer}.og", source=False, destination=True, plugs=True) or []
                # we need to disconnect the dga visualizer from the heat map blendshape and mesh before deleting it
            if input_connection and output_connection:
                cmds.disconnectAttr(input_connection[0], f"{self.dga_visualizer}.ig")
                cmds.disconnectAttr(f"{self.dga_visualizer}.og", output_connection[0])
                cmds.connectAttr(input_connection[0], output_connection[0], force=True)
            cmds.delete(self.dga_visualizer)

    def _create_dga_heat_maps_node_network(self):
        """
        Create the nodes for the heat map setup.
        """
        # let's check if the heat_mesh exists before creating the dga nodes since we need to connect them to it
        if not self.heat_map_mesh:
            raise ValueError("Heat map mesh not found. Cannot create DGA heat map node network.")
        if not self.heat_map_blendshape:
            raise ValueError("Heat map blendshape not found. Cannot create DGA heat map node network.")
        # deleting the existing nodes if they exist to avoid duplicates
        self._delete_dga_heat_maps_node_network()
        # creating the dga delta node
        delta_node_name = f"{self.editor_base_name}_{ENVIRONMENT.DGA_DELTA_STRING_IDENTIFIER}"
        delta_node = cmds.createNode("dgaDelta", name=delta_node_name)
        # link to the message attribute for easy access
        attrUtils.add_message_attr(self.container.name, ENVIRONMENT.DGA_DELTA_STRING_IDENTIFIER, delta_node)
        self.container.add_member(delta_node)
        # now we neeed to connect the delta node to the heat map blendshape and mesh
        heat_map_shape = self.heat_map_blendshape.get_base()[0]
        heat_original_mesh = self.heat_map_blendshape.get_original_geometry()
        cmds.connectAttr(f"{heat_map_shape}.outMesh", f"{delta_node}.inputGeometry", force=True)
        cmds.connectAttr(f"{heat_original_mesh}.outMesh", f"{delta_node}.originalGeometry", force=True)
        # now let's create the dga visualizer node
        visualizer_node_name = f"{self.editor_base_name}_{ENVIRONMENT.DGA_VISUALIZER_STRING_IDENTIFIER}"
        visualizer_node = cmds.createNode("dgaVisualizer", name=visualizer_node_name)
        # link to the message attribute for easy access
        attrUtils.add_message_attr(self.container.name, ENVIRONMENT.DGA_VISUALIZER_STRING_IDENTIFIER, visualizer_node)
        self.container.add_member(visualizer_node)
        # connecting the visualizer node to the delta node and to the heat map mesh
        base_shape = self.blendshape.get_base()
        if not base_shape:
            raise ValueError("Base shape not found in main blendshape. Cannot connect DGA visualizer node.")
        base_shape_input = cmds.listConnections(f"{base_shape[0]}.inMesh",
                                                     source=True,
                                                     destination=False,
                                                     plugs=True)
        if not base_shape_input:
            raise ValueError("Base shape does not have an input mesh connection. Cannot connect DGA visualizer node.")
        cmds.connectAttr(base_shape_input[0], f"{visualizer_node}.inputGeometry", force=True)
        cmds.connectAttr(f"{visualizer_node}.outputGeometry", f"{base_shape[0]}.inMesh", force=True)
        # now let's connect the dgaDelta attribute node to the dgaVisualizer
        cmds.connectAttr(f"{delta_node}.outputAttributes[0]", f"{visualizer_node}.inputAttributes[0]", force=True)
        # finally we need to set normalization mode to 0 static 1 dynamic 
        cmds.setAttr(f"{visualizer_node}.normalizationMode", 1)
        cmds.setAttr(f"{base_shape[0]}.displayColors", 1)
        cmds.setAttr(f"{base_shape[0]}.materialBlend", 3)

    def _create_heat_map_blendshape(self):
        """
        Create the blendshape node with an empty target.
        The blendshape out mesh will be connected into the heat map node network.
        """
        if self.heat_map_blendshape and self.heat_map_mesh:
            heat_weight = self.heat_map_blendshape.get_weight_by_name("heatMapTarget")
            self.heat_map_blendshape.set_weight_value(heat_weight, 1.0)
            return
        # we need to create a mesh node to connect to.
        heat_map_geo_name = f"{self.editor_base_name}_{ENVIRONMENT.HEAT_MAP_MESH_STRING_IDENTIFIER}"
        heat_map_geo = self.duplicate_base_mesh_neutral_state(heat_map_geo_name)
        cmds.setAttr(f"{heat_map_geo}.v", 0)
        attrUtils.add_message_attr(self.container.name,
                                   ENVIRONMENT.HEAT_MAP_MESH_STRING_IDENTIFIER,
                                   heat_map_geo)
        self.container.add_mesh_as_member(heat_map_geo)

        heat_blendshape_name = f"{self.editor_base_name}_{ENVIRONMENT.HEAT_MAP_BLENDSHAPE_STRING_IDENTIFIER}"
        heat_blendshape =self.add_new_blendshape_to_container(blendshape_name=heat_blendshape_name,
                                                              mesh_name=heat_map_geo,
                                                              container=self.container,
                                                              message_attr=ENVIRONMENT.HEAT_MAP_BLENDSHAPE_STRING_IDENTIFIER,
                                                              parent_directory_index=0)

        parent_dir_id = self.blendshape.mid_layer_parent
        self.heat_map_blendshape = Blendshape(heat_blendshape)
        self.heat_map_blendshape.set_mid_layer_parent(parent_dir_id)

        heat_weight = self.heat_map_blendshape.add_target("heatMapTarget")
        self.heat_map_blendshape.set_weight_value(heat_weight, 1.0)

    @property
    def locked_shapes(self):
        if not cmds.attributeQuery("lockedShapes", node=self.container.name, exists=True):
            attrUtils.add_tag(self.container.name, "lockedShapes", "")
        shapes_list_str = attrUtils.get_tag(self.container.name, "lockedShapes")
        locked_shapes_names = shapes_list_str.split(",") if shapes_list_str else []
        locked_shapes = set()
        for shape_name in locked_shapes_names:
            shape = self.network.get_shape(shape_name)
            locked_shapes.add(shape)

        return locked_shapes

    @locked_shapes.setter
    def locked_shapes(self, shapes: set):
        if not cmds.attributeQuery("lockedShapes", node=self.container.name, exists=True):
            attrUtils.add_tag(self.container.name, "lockedShapes", "")
        shapes_list_str = ",".join(sorted(shapes)) if shapes else ""

        cmds.setAttr(f"{self.container.name}.lockedShapes", shapes_list_str, type="string") 

    @property
    def heat_map_display_state(self):
        if self.dga_visualizer:
            return True
        return False

    @property
    def uuid(self):
        """Return the UUID of the Blue Steel rig container."""
        return self.container_view.uuid

    @property
    def name(self):
        if self.container:
            return self.container.name
        else:
            return None
    @property
    def split_map_edit_mesh(self):
        return attrUtils.get_message_attr(self.container.name, ENVIRONMENT.SPLIT_MAP_EDIT_MESH_ATTR_STRING_IDENTIFIER)

    @property
    def split_map_edit_blendshape(self):
        return attrUtils.get_message_attr(self.container.name, ENVIRONMENT.SPLIT_MAP_EDIT_BLENDSHAPE_ATTR_STRING_IDENTIFIER)
        
    @property
    def main_blendshape_name(self):
        return attrUtils.get_message_attr(self.container.name, ENVIRONMENT.MAIN_BLENDSHAPE_STRING_IDENTIFIER)
    @property
    def split_blendshape_name(self):
        return attrUtils.get_message_attr(self.container.name, ENVIRONMENT.SPLIT_BLENDSHAPE_STRING_IDENTIFIER)
    @property
    def work_blendshape_name(self):
        return attrUtils.get_message_attr(self.container.name, ENVIRONMENT.WORK_BLENDSHAPE_STRING_IDENTIFIER)
    @property
    def heat_map_blendshape_name(self):
        return attrUtils.get_message_attr(self.container.name, ENVIRONMENT.HEAT_MAP_BLENDSHAPE_STRING_IDENTIFIER)
    @property
    def split_attr_grp(self):
        return attrUtils.get_message_attr(self.container.name, ENVIRONMENT.SPLIT_ATTR_GRP_STRING_IDENTIFIER)

    @property
    def dga_visualizer(self):
        return attrUtils.get_message_attr(self.container.name, ENVIRONMENT.DGA_VISUALIZER_STRING_IDENTIFIER)
    
    @property
    def dga_delta(self):
        return attrUtils.get_message_attr(self.container.name, ENVIRONMENT.DGA_DELTA_STRING_IDENTIFIER)
    
    @property
    def delta_map(self):
        return attrUtils.get_message_attr(self.container.name, ENVIRONMENT.DELTA_MAP_STRING_IDENTIFIER)

    @property
    def face_ctrl(self):
        return attrUtils.get_message_attr(self.container.name, ENVIRONMENT.FACE_CTRL_STRING_IDENTIFIER)

    @property
    def heat_map_mesh(self):
        return attrUtils.get_message_attr(self.container.name, ENVIRONMENT.HEAT_MAP_MESH_STRING_IDENTIFIER)

    @property
    def node_network_container(self):
        node_network_name = attrUtils.get_message_attr(self.container.name, ENVIRONMENT.NODE_NETWORK_CONTAINER_STRING_IDENTIFIER)
        if node_network_name:
            return Container(node_network_name)
        return None

    @property
    def current_heat_map_target(self):
        if self.heat_map_blendshape is None:
            return None
        heat_map_target_weight = self.heat_map_blendshape.get_weight_by_name("heatMapTarget")
        if heat_map_target_weight is None:
            return None
        self.heat_map_blendshape.get_target_in
        return None

    @property
    def base_mesh(self):
        """
        Returns the base mesh for the Blue Steel rig.
        Returns:
            str: The name of the base mesh.
        """
        return attrUtils.get_message_attr(self.container.name, ENVIRONMENT.BASE_MESH_STRING_IDENTIFIER)

    @property
    def editor_base_name(self):
        name_tokens = self.container.name.split("_")[:-1]
        return "_".join(name_tokens)

    @property
    def blendshapes(self):
        blendshapes = {}
        for blendshape in [self.blendshape,
                           self.split_blendshape,
                           self.work_blendshape,
                           self.heat_map_blendshape]:
            if blendshape is not None:
                blendshapes[blendshape.name] = blendshape
        return blendshapes
    
    def exists(self):
        """
        Check if the Blue Steel rig still exists in the scene.
        Returns:
            bool: True if the rig exists, False otherwise.
        """
        return cmds.objExists(self.container.name)

    def unlock_all_shapes(self):
        """
        Unlock all shapes in the Blue Steel rig.
        Returns:
            None
        """
        self.locked_shapes = set()

    def fix_mid_layer_blendshapes_indices_position(self):
        """
        Fix the position of the blendshape indices for the mid layer blendshapes.
        Sometimes the blendshapes disappear because the midLayers are not in the correct position in the shapeEditor Manager"""
        # get the shapeEditorManager.blendShapeDirectory available indices
        blendshape_parent_directory_indices = []
        available_indices = cmds.getAttr(f"{self.shape_editor_manager}.blendShapeDirectory", multiIndices=True) or []
        
        for blendshape in [self.blendshape, self.split_blendshape, self.work_blendshape]:
            if blendshape is None:
                continue
            base_directory_indices = cmds.getAttr(f"{self.shape_editor_manager}.blendShapeDirectory[0].childIndices") or []
            mid_layer_index = blendshape.mid_layer_id
            directory_index = None
            for i in available_indices:
                directory_indices = cmds.getAttr(f"{self.shape_editor_manager}.blendShapeDirectory[{i}].childIndices") or []
                if mid_layer_index in directory_indices:
                    # we found in which directory the mid layer blendshape is
                    directory_index = i
                    break
            if directory_index is None or directory_index == 0:
                # we need to add this blendshape to the base directory
                if mid_layer_index not in base_directory_indices:
                    base_directory_indices.append(mid_layer_index)
                    cmds.setAttr(f"{self.shape_editor_manager}.blendShapeDirectory[0].childIndices",
                                 base_directory_indices, type="Int32Array")
            else:
                if -directory_index not in base_directory_indices:
                    base_directory_indices.append(-directory_index)
                    cmds.setAttr(f"{self.shape_editor_manager}.blendShapeDirectory[0].childIndices",
                                 base_directory_indices, type="Int32Array")
            



        # we need to check if the indices of the mid layer blendshapes are in the available indices

    
    #############################################################################################
    def build_network(self):
        """
        Build the network from scratch based on the blendshape weights.
        This will remove all the existing shapes in the network and rebuild it.
        """
        #TODO: THIS NEEDS TO BE UPDATED WITH THE set_blendshape LOGIC FROM THE NETWORK CLASS
        start = time.time()
        if VERBOSE:
            print("Building network...")
        self.network = Network(separator=self.separator)
        blend_weights = self.blendshape.get_weights() or []
        sorted_weights = utilities.sort_for_insertion(blend_weights, self.separator)
        for shape_weight in sorted_weights:
            shape = self.network.create_shape(shape_weight) # recreating the shape instance
            shape.weight_id = shape_weight.id
            shape.muted = self.blendshape.get_target_mute_state(shape_weight)
            if shape.muted:
                self.network.muted_shapes.add(shape)
            self.network.add_shape(shape)
        # if self.network._shapes.invalid_shapes:
        #     shape_list_str = "    \n".join([str(s) for s in self.network._shapes.invalid_shapes])
        #     print(f"Warning: The following shapes are invalid and were added as InvalidShape:\n{shape_list_str}")
        if TIMED:
            print(f"Finished building network in {time.time() - start:.2f} seconds.")
        self.network_rebuild_count += 1

    def select_base_mesh(self):
        """
        Select the head mesh in the scene.
        """
        head_mesh = self.base_mesh
        if head_mesh and cmds.objExists(head_mesh):
            cmds.select(head_mesh, replace=True)


    def sync_network(self):
        """
       Sync up the network with self.blendshape
        """
        if self.network == self.blendshape.get_weights():
            if VERBOSE:
                print("Network is already in sync")
            return
        if VERBOSE:
            print("Syncing network...")
        self.build_network()

    def zero_out(self):
        """
        Zero out all the primary shapes in the Blue Steel rig.
        Returns:
            None
        """
        if self.face_ctrl is None:
            raise ValueError("Face control not found in the editor.")
        for shape in self.network.get_primary_shapes():
            #self.set_primary_shape_value(shape, 0.0)
            cmds.setAttr(f"{self.face_ctrl}.{shape}", 0.0)

    def get_non_editable_face_ctrl_attributes(self):
        """
        Get the non-editable attributes of the editor's face control.

        Returns:
            list[str]: Names of the non-editable attributes.
        """
        face_ctrl = self.face_ctrl
        if not face_ctrl or not cmds.objExists(face_ctrl):
            return []
        keyable_attributes = self.get_face_ctrl_keyable_attributes()
        non_editable = []
        for attr in keyable_attributes:
            if not attrUtils.is_attr_editable(f"{face_ctrl}.{attr}"):
                non_editable.append(attr)
        return non_editable

    def get_face_ctrl_keyable_attributes(self):
        """
        Get the keyable attributes of the editor's face control.

        The face control is created with its transformation and visibility
        channels unkeyable, so the returned names are the shape values that can
        be animated on the control. Returns an empty list when the editor has
        no face control in the scene.

        Returns:
            list[str]: Sorted attribute names that can be keyed on the control.
        Example:
            >>> editor.get_face_ctrl_keyable_attributes()
            ['jawOpen', 'lipCornerL']
        """
        face_ctrl = self.face_ctrl
        
        if not face_ctrl or not cmds.objExists(face_ctrl):
            return []
        attributes = cmds.listAttr(face_ctrl, keyable=True, scalar=True) or []
        primary_shapes = self.network.get_primary_shapes()
        return sorted(attribute for attribute in attributes if attribute in primary_shapes)

    def face_ctrl_key_times(self):
        """
        Get every key time of the editor's face control.

        A single ``keyframe`` query covers all the animated channels of the
        control, so the result is the timeline positions a previous/next keyframe
        navigation can jump to.

        Returns:
            list[float]: Sorted, de-duplicated key times in frames. Empty when
                the control is missing or not animated.
        Example:
            >>> editor.face_ctrl_key_times()
            [1.0, 12.0, 24.0]
        """
        face_ctrl = self.face_ctrl
        if not face_ctrl or not cmds.objExists(face_ctrl):
            return []
        try:
            key_times = cmds.keyframe(face_ctrl, query=True, timeChange=True) or []
        except Exception:
            return []
        return sorted({round(float(key_time), 6) for key_time in key_times})

    @undoable
    def key_face_ctrl(self, time=None):
        """
        Set a keyframe on every keyable attribute of the face control.

        All the channels are keyed at the current time or the given time in a single
        ``setKeyframe`` call, so the whole operation is one undo step. Nothing
        is keyed when the editor has no face control in the scene or when the
        control exposes no keyable attributes.
        Parameters:
            time (int, optional): The time at which to set the keyframe. Defaults to the current time.
        Returns:
            list[str]: The attribute names that were keyed.
        Example:
            >>> editor.key_face_ctrl()
            ['jawOpen', 'lipCornerL']
        """
        face_ctrl = self.face_ctrl
        if not face_ctrl or not cmds.objExists(face_ctrl):
            return []
        shape_names = self.get_face_ctrl_keyable_attributes()
        if not shape_names:
            return []
        self.key_shapes(shape_names,
                        time=time,
                        input_tangent_space="linear",
                        output_tangent_space="linear")
        return shape_names

    def face_ctrl_channels(self, shape_names):
        """
        Filter shape names down to the channels the face control owns.

        Parameters:
            shape_names (Iterable[str]): Shape/primary names to filter.

        Returns:
            list[str]: The names that exist as attributes on the face control,
                de-duplicated and in the given order.
        """
        face_ctrl = self.face_ctrl
        if not face_ctrl or not cmds.objExists(face_ctrl):
            return []
        channels = []
        for shape_name in shape_names or []:
            name = str(shape_name)
            if not name or not cmds.attributeQuery(name, node=face_ctrl, exists=True):
                continue
            channels.append(name)
        return list(dict.fromkeys(channels))

    @undoable
    def key_shapes(self, shape_names, time=None, input_tangent_space=None, output_tangent_space=None):
        """
        Set a keyframe on the given primary channels of the face control.

        All the channels are keyed at the current time in a single
        ``setKeyframe`` call, so the operation is one undo step.

        Parameters:
            shape_names (Iterable[str]): Shape/primary names to key.
            time (int, optional): The time at which to set the keyframe. Defaults to the current time.
            input_tangent_space (str): The input tangent space mode for the keyframe, passed to ``setKeyframe``.
            output_tangent_space (str): The output tangent space mode for the keyframe, passed to ``setKeyframe``.

        Returns:
            list[str]: The channels that were keyed.
        Example:
            >>> editor.key_shapes(["jawOpen"])
            ['jawOpen']
        """
        channels = self.face_ctrl_channels(shape_names)
        if not channels:
            return []
        if input_tangent_space is None:
            input_tangent_space = cmds.keyTangent(query=True,g=True, itt=True)
        if output_tangent_space is None:
            output_tangent_space = cmds.keyTangent(query=True,g=True, ott=True)
        if time is None:
            time = cmds.currentTime(query=True)
        cmds.setKeyframe(self.face_ctrl,
                         attribute=channels,
                         time=time,
                         itt=input_tangent_space,
                         ott=output_tangent_space)
        return channels

    @undoable
    def remove_shape_keys(self, shape_names, current_frame_only: bool = True):
        """
        Remove the keyframes of the given primary channels.

        Parameters:
            shape_names (Iterable[str]): Shape/primary names to unkey.
            current_frame_only (bool): Remove only the key on the current frame
                (channel-box style) when ``True``; remove every key of the
                channels when ``False``.

        Returns:
            list[str]: The channels that were cut.
        Example:
            >>> editor.remove_shape_keys(["jawOpen"])
            ['jawOpen']
        """
        channels = self.face_ctrl_channels(shape_names)
        if not channels:
            return []
        if current_frame_only:
            current_frame = cmds.currentTime(query=True)
            cmds.cutKey(
                self.face_ctrl,
                attribute=channels,
                time=(current_frame, current_frame),
                clear=True,
            )
        else:
            cmds.cutKey(self.face_ctrl, attribute=channels)
        return channels

    @undoable
    def break_shape_connections(self, shape_names):
        """
        Break only incoming connections to the given face-control channels.

        As with the channel box's Break Connections, upstream drivers stop
        driving the selected channels. Outgoing connections are preserved so
        the face control continues to drive the blendshape weights / network.

        Parameters:
            shape_names (Iterable[str]): Shape/primary names to disconnect.

        Returns:
            list[str]: The channels that had at least one connection broken.
        Example:
            >>> editor.break_shape_connections(["jawOpen"])
            ['jawOpen']
        """
        channels = self.face_ctrl_channels(shape_names)
        if not channels:
            return []
        broken_channels = []
        for channel in channels:
            plug = f"{self.face_ctrl}.{channel}"
            try:
                incoming = cmds.listConnections(plug, source=True, destination=False, plugs=True) or []
            except Exception:
                incoming = []
            for source_plug in dict.fromkeys(incoming):
                try:
                    cmds.disconnectAttr(source_plug, plug)
                    broken_channels.append(channel)
                except Exception:
                    continue
        return list(dict.fromkeys(broken_channels))

    def _store_current_pose(self):
        """
        Store the current pose of the Blue Steel rig.
        This will store the current values of all the primary shapes in the rig.
        """
        if self.face_ctrl is None:
            raise ValueError("Face control not found in the editor.")
        for shape in self.network.get_primary_shapes():
            value = cmds.getAttr(f"{self.face_ctrl}.{shape}")
            self._stored_pose[shape] = value

    def _restore_stored_pose(self):
        """
        Restore the stored pose of the Blue Steel rig.
        This will set the values of all the primary shapes in the rig to the stored values.
        """
        if self.face_ctrl is None:
            raise ValueError("Face control not found in the editor.")
        for shape, value in self._stored_pose.items():
            try:
                cmds.setAttr(f"{self.face_ctrl}.{shape}", value)
            except Exception as e:
                print(f"Warning: Could not restore shape '{shape}' to value {value}. Error: {e}")

    def set_primary_shape_value(self, shape: Shape, value: float):
        """
        Set the value of a primary shape in the Blue Steel rig.
        Parameters:
            shape (Shape): The shape to set the value for
            value (float): The value to set the shape to
        """
        value = round(value, 2)
        # print(f"Setting primary shape '{shape}' to value {value}.")
        if shape.type != "PrimaryShape":
            raise ValueError(f"Shape '{shape}' is not a primary shape.")
        w = self.blendshape.get_weight_by_name(shape)
        if w is None:
            raise ValueError(f"Shape '{shape}' not found in the blendshape.")
        controller_attr = f"{self.face_ctrl}.{shape}"
        blend_attr = f"{self.blendshape.name}.{shape}"
        if not cmds.objExists(controller_attr):
            raise ValueError(f"Controller attribute '{controller_attr}' does not exist.")
        cmds.setAttr(controller_attr, value)
        shape_value = round(cmds.getAttr(blend_attr), 2)
        if shape_value != value:
            raise ValueError(f"Failed to set shape '{shape}' to value {value}. Current value is {shape_value}.")

    @undoable
    def delete_work_shapes(self, work_shape_names: list):
        """
        Delete multiple work shapes from the blendshape and remove their connections.
        Parameters:
            work_shape_names (list): A list of work shape names to delete
        """
        for work_shape_name in work_shape_names:
            self.delete_work_shape(work_shape_name)

    def get_work_blendshape_connected_targets_weights(self):
        """
        Get the weights of the targets connected to the work blendshape.
        Returns:             
        list: A list of weights of the targets connected to the work blendshape
        """
        connected_weights = []
        if self.work_blendshape is None:
            return connected_weights
        connected_targets = self.work_blendshape.get_connected_targets()
        for connected_target in connected_targets:
            weight = self.work_blendshape.get_weight_by_id(connected_target)
            if weight is not None and weight not in connected_weights:
                connected_weights.append(weight)
        return connected_weights

    def get_work_shape_edit_mesh(self, weight:Weight)->str:
        """
        Get the name of the shape connected to a work blendshape weight.
        Parameters:
            weight (Weight): The weight to get the connected shape for
        Returns:
            str: The name of the connected shape, or None if no shape is connected
        """
        if self.work_blendshape is None:
            raise ValueError("Work blendshape not found.")
        return self.work_blendshape.get_mesh_connected_to_target(weight.id)

    def add_shape_to_locked_shapes(self, shape_name: str):
        """
        Add a shape to the locked shapes set. Locked shapes cannot be deleted or have their connections removed.
        Parameters:
            shape_name (str): The name of the shape to lock
        """
        shape = self.network.get_shape(shape_name)
        if shape is None:
            raise ValueError(f"Shape '{shape_name}' not found in the network.")
        locked = self.locked_shapes
        locked.add(shape)
        self.locked_shapes = locked

    @undoable
    def extract_work_shape(self, work_shape_name: str):
        """
        Extract the work shape to a geometry retaining the current pose.
        that pose will be used as a negative shape to extract the delta.
        """
        current_sculpt_target = self.work_blendshape.get_sculpt_target_indices()[0]
        work_weight = self.work_blendshape.get_weight_by_name(work_shape_name)
        if work_weight is None:
            raise ValueError(f"Work shape '{work_shape_name}' not found in blendshape.")
        # let's get the value of the weight of the work shape to extract the current pose
        work_value = self.work_blendshape.get_weight_value(work_weight)
        if work_value != 1.0:
            raise ValueError(f"Work shape '{work_shape_name}' weight value is {work_value}. Please set it to 1.0 before extracting.")
        # we need to disable the work shape.
        current_mute_state = self.get_work_shape_muted_state(work_weight)
        edit_mesh = cmds.duplicate(self.base_mesh, name=f"{work_shape_name}_editMesh")[0]
        edit_mesh_shape = cmds.listRelatives(edit_mesh, shapes=True, fullPath=True)[0]
        self.set_work_shape_mute_state(work_weight, True)
        # we need to create an extraction mesh
        negative_mesh = cmds.duplicate(self.base_mesh, name=f"{work_shape_name}_negativeMesh")[0]
        extracted_mesh = self.duplicate_base_mesh_neutral_state(f"{work_shape_name}_extractionMesh")
        # we need to create a blendshape to extract the delta between the current pose and the neutral pose
        extraction_blendshape = cmds.blendShape(edit_mesh_shape,
                                                negative_mesh,
                                                extracted_mesh,
                                                name=f"{work_shape_name}_extractionBlendshape",
                                                weight =[(0, 1.0),(1, -1.0)])[0]
        # we need to set the edit mesh as sculpt target
        
        if current_sculpt_target == work_weight.id:
            # if the current sculpt target is the same as the work shape we are extracting, we need to set it to another target to avoid issues with the extraction blendshape
            cmds.sculptTarget(self.work_blendshape.name, e=True, t=-1)
        # we need to connect the extracted mesh to the work blendshape target
        self.work_blendshape.connect_mesh_to_target(work_weight.id, extracted_mesh)
        # we can delete the negative mesh and the extracted mesh empty transform.
        cmds.delete(negative_mesh)
        self.set_work_shape_mute_state(work_weight, current_mute_state)
        # we can translate the group to the side for better visibility
        move_offset = mayaUtils.calculate_mesh_bounding_box_offset(self.base_mesh)
        cmds.move(move_offset[0], 0, 0, edit_mesh, relative=True, worldSpace=True)
        cmds.setAttr(f"{extracted_mesh}.visibility", 0)
        # we create a group to hold the edit mesh and the extracted mesh
        group_name = f"{work_shape_name}_extractionGroup"
        group  = cmds.createNode("transform", name=group_name)
        #print(f"Created extraction group '{group_name}' for work shape '{work_shape_name}'.")
        cmds.parent(edit_mesh, group)
        cmds.parent(extracted_mesh, group)

    def remove_shape_from_locked_shapes(self, shape_name: str):
        """
        Remove a shape from the locked shapes set.
        Parameters:
            shape_name (str): The name of the shape to unlock
        """
        #print(f"Removing shape '{shape_name}' from locked shapes.")
        shape = self.network.get_shape(shape_name)
        if shape is None:
            raise ValueError(f"Shape '{shape_name}' not found in the network.")
        locked = self.locked_shapes
        if shape in locked:
            locked.discard(shape)
        self.locked_shapes = locked

    def delete_work_shape(self, work_shape_name: str):
        """
        Delete a work shape from the blendshape and remove its connections.
        Parameters:
            work_shape_name (str): The name of the work shape to delete
        """
        w = self.work_blendshape.get_weight_by_name(work_shape_name)
        if w is None:
            raise ValueError(f"Work shape '{work_shape_name}' not found in blendshape.")
        parent_dir = self.work_blendshape.get_weight_parent_directory(w)
        if parent_dir.index != 0: # we cannot remove the root directory
            self.work_blendshape.remove_target_dir(parent_dir)
        else:
            print(f"Warning: Work shape '{work_shape_name}' does not have a parent directory. Skipping parent directory removal.")
        driver = self.work_blendshape.get_weight_driver(w)
        if driver:
            cmds.delete(driver)
        self.work_blendshape.remove_target(w)
        self._remove_work_shapes_from_sorting([work_shape_name])

    @undoable
    def disconnect_work_shape_drivers(self, work_shape_name: str, drivers_list: list = []):
        """
        Disconnect a work shape from the face control.
        Parameters:
            work_shape_name (str): The name of the work shape to disconnect
            drivers_list (list, optional): The list of driver shapes to disconnect from the work shape.
            If empty, disconnect all drivers.
        """
        w = self.work_blendshape.get_weight_by_name(work_shape_name)
        if w is None:
            raise ValueError(f"Work shape '{work_shape_name}' not found in blendshape.")
        driver_nodes = self.get_work_shape_driver_nodes(work_shape_name)
        if not driver_nodes: # there are no connections here.
            return
        if not drivers_list: # we are freeing the work shape from all the connections.
            cmds.delete(driver_nodes)
            return
        connected_driver_shapes = self.get_work_shape_driver_shapes(work_shape_name)
        if all(driver not in connected_driver_shapes for driver in drivers_list):
            return
        # it is faster to delete the nodes and recreate the connections
        cmds.delete(driver_nodes)
        shapes_to_reconnect = [shape for shape in connected_driver_shapes if shape not in drivers_list]
        for connected_driver_shape in shapes_to_reconnect:
            self.connect_work_blendshape_weight_to_blendshape_weight(work_shape_name, connected_driver_shape)


    def get_work_shape_driver_shapes(self, work_shape_name: str)->list:
        """
        Get the shapes driving the work shape.
        Parameters:
            work_shape_name (str): The name of the work shape
        Returns:
            list: A list of the names of the driver shapes, or an empty list if not found
        """
        connected_shapes = []
        driver_nodes = self.get_work_shape_driver_nodes(work_shape_name)
        driver_node = driver_nodes.get("driver")
        average_node = driver_nodes.get("average")
        if driver_node is None:
            return connected_shapes
        if average_node is None:
            input_plug = f"{driver_node}.input"
        else:
            input_plug = f"{average_node}.input1D"

        connections = cmds.listConnections(input_plug, plugs=True) or []
        for conn in connections:
            if conn.startswith(f"{self.blendshape.name}."):
                primary_shape_name = conn.split(".")[-1]
                connected_shapes.append(primary_shape_name)
        return connected_shapes

    def get_shapes_with_connected_work_shapes(self, unmuted_only: bool=False) -> dict:
        """
        Create a dictionary with the primary shapes that have work shapes connected to them.
        Parameters:
            unmuted_only (bool): If True, only include work shapes that are unmuted.
        Returns:
            dict: A dictionary where the key is the primary shape name and the value is a list of work shape
            names that are connected to it.
        """
        shapes_with_connected_work_shapes = {}
        work_weights = self.work_blendshape.get_weights() or []
        for work_weight in work_weights:
            if unmuted_only and self.get_work_shape_muted_state(work_weight):
                continue
            primary_shape_names = self.get_work_shape_driver_shapes(work_weight)
            if primary_shape_names:
                for primary_shape_name in primary_shape_names:
                    if primary_shape_name not in shapes_with_connected_work_shapes:
                        shapes_with_connected_work_shapes[primary_shape_name] = []
                    shapes_with_connected_work_shapes[primary_shape_name].append(work_weight)
        return shapes_with_connected_work_shapes

    
    def get_connected_work_shapes(self)->dict:
        """
        Create a dictionary with the work shapes that are connected to the main blendshape.

        Returns:
            dict: A dictionary where the key is the work shape name and the value is the primary shape name that is driving it.
        """
        connected_work_shapes = {}
        work_weights = self.work_blendshape.get_weights() or []
        for work_weight in work_weights:
            primary_shape_names = self.get_work_shape_driver_shapes(work_weight)
            if primary_shape_names:
                connected_work_shapes[work_weight] = primary_shape_names[0]
        return connected_work_shapes

    @undoable
    def apply_selected_work_shapes(self, selected_work_shapes: list):
        """
        Apply the selected work shapes to their linked primary shapes.

        Parameters:
            selected_work_shapes (list): A list of work shape names to apply.
        """
        self._store_current_pose()
        work_shapes_to_delete = []
        for work_shape in selected_work_shapes:
            driver_shapes = self.get_work_shape_driver_shapes(work_shape)
            if not driver_shapes:
                continue
            work_shapes_to_delete.append(work_shape)
            scale_factor = self.get_work_shape_multiply_factor(work_shape)
            delta_multiplier = 1.0 / len(driver_shapes)
            work_weight = self.work_blendshape.get_weight_by_name(work_shape)
            work_shape_weight_map = np.asarray(
                self.work_blendshape.get_weight_map_values(work_weight.id), dtype=np.float64
            ).reshape(-1)
            work_delta = self.work_blendshape.get_target_delta(work_weight.id)
            if work_shape_weight_map.size != work_delta.shape[0]:
                raise ValueError(
                    f"Weight map for work shape '{work_shape}' has {work_shape_weight_map.size} values "
                    f"but its delta has {work_delta.shape[0]} vertices."
                )
            # Scale each vertex delta by its per-vertex weight, matching
            # Blendshape.apply_weight_map_to_target.
            masked_delta = work_delta * work_shape_weight_map[:, np.newaxis]
            masked_delta *= delta_multiplier * scale_factor
            for driver_shape in driver_shapes:

                shape_weight = self.blendshape.get_weight_by_name(driver_shape)
                shape_delta = self.blendshape.get_target_delta(shape_weight.id)
                self.blendshape.set_target_delta(shape_weight.id, shape_delta + masked_delta)
        self.delete_work_shapes(work_shapes_to_delete)

    @undoable
    def apply_active_work_shapes(self):
        """
        Apply the active work shapes to their linked primary shapes.
        """
        self._store_current_pose()
        connected_shapes = self.get_shapes_with_connected_work_shapes(unmuted_only=True)
        # we need to get all the work shapes valuesget_shapes_with_connected_work_shapes
        unlinked_work_shapes_values= {}
        committed_connected_shapes = set()
        shapes_to_commit = {}
        work_shapes_to_delete = set()
        for work_shape_weight in self.work_blendshape.get_weights() or []:
            if not self.get_work_shape_driver_nodes(work_shape_weight).get("driver"):
                unlinked_work_shapes_values[work_shape_weight] = self.work_blendshape.get_weight_value(work_shape_weight)
                self.work_blendshape.set_weight_value(work_shape_weight, 0)
            
        for connected_shape in connected_shapes:
            # we need to set the pose to the shape
            current_shape = self.get_shape(connected_shape)
            self.set_shape_pose(current_shape)
            committed_connected_shapes.add(connected_shape)
            linked_work_shapes = connected_shapes[connected_shape]
            work_shapes_to_delete.update(linked_work_shapes)
            # we can duplicate the base mesh and commit the shape.
            dup = cmds.duplicate(self.base_mesh, name=connected_shape)[0]
            shapes_to_commit[connected_shape] = dup
        try:
            self.disable_all_deformers()
            for connected_shape in utilities.sort_for_insertion(shapes_to_commit.keys(), self.separator):
                shape_to_commit = shapes_to_commit[connected_shape]
                self.commit_shape(connected_shape, shape_to_commit)
            # restore the unlinked work shapes values
            for work_shape_weight in unlinked_work_shapes_values:
                self.work_blendshape.set_weight_value(work_shape_weight, unlinked_work_shapes_values[work_shape_weight])
            # delete the work shapes that are no longer needed
            for work_shape in work_shapes_to_delete:
                self.delete_work_shape(work_shape)

        finally:
            self.enable_all_deformers()
            # we need to delete the commit meshes
            shapes_to_delete = list(shapes_to_commit.values())
            cmds.delete(shapes_to_delete)
            self._restore_stored_pose()


        formatted_committed_shapes ='\n      '.join(shapes_to_commit.keys())
        print(f"================================================================")
        print(f"Applied active work shapes to their linked primary shapes:\n      {formatted_committed_shapes}")
        print(f"================================================================")
        return committed_connected_shapes

    def get_work_shape_driver_nodes(self, work_shape_name: str) -> dict:
        """
        This method is to get the driver nodes if an empty list is returned the weight is not connected
        if the list has one element it means that there is only one shape driving the work shape.
        if the list has two elements it means there is more than one shape driving the work shape and driven
        key node will be returned as first element and an average node as the second element.
        Returns:
            dict: A dictionary containing driver nodes for the given work shape.
                  The keys can be "driver", "average"
        """
        result = {"driver": None, "average": None}
        if self.work_blendshape is None or not isinstance(self.work_blendshape, Blendshape):
            return result
        weight = self.work_blendshape.get_weight_by_name(work_shape_name)
        if weight is None:
            return result
        driver_node = self.work_blendshape.get_weight_driver(weight)
        if not driver_node:
            return result   
        # let's check if the driver node is a driven key node
        if cmds.nodeType(driver_node) in ["animCurveUL",
                                          "animCurveUA",
                                          "animCurveUT",
                                          "animCurveUU",]:
            result["driver"] = driver_node
            driver_node = cmds.listConnections(f"{driver_node}.input")
            if driver_node is None:
                return result
            driver_node = driver_node[0]
        if cmds.nodeType(driver_node) == "plusMinusAverage":
            result["average"] = driver_node
        return result

    def _create_work_shape_set_driven_key(self, work_shape_name: str, shape_name: str) -> str:
        """
        Create a set driven key connection between a work shape and a primary shape.
        Parameters:
            work_shape_name (str): The name of the work shape to connect
            shape_name (str): The name of the primary shape to connect to
        Returns:
            str: The name of the driver node created for the set driven key connection.
        """
        work_shape_weight = self.work_blendshape.get_weight_by_name(work_shape_name)
        if work_shape_weight is None:
            raise ValueError(f"Work shape '{work_shape_name}' not found in blendshape.")
        shape_weight  = self.blendshape.get_weight_by_name(shape_name)
        if shape_weight is None:
            raise ValueError(f"Shape '{shape_name}' not found in blendshape.")
        # let's check if there is a driven key already. If there is we need to remove it before creating a new one
        driver = self.work_blendshape.get_weight_driver(work_shape_weight)

        if driver and cmds.nodeType(driver) in ["animCurveUL", "animCurveUA", "animCurveUT", "animCurveUU"]:
            cmds.delete(driver)

        # if the drive still exists that means that some manual connections were made
        # and we need to disconnect them before creating the driven key connection
        input_connection = cmds.listConnections(f"{self.work_blendshape.name}.{work_shape_name}",
                                                source=True,
                                                destination=False,
                                                plugs=True) or []
        for conn in input_connection:
            cmds.disconnectAttr(conn, f"{self.work_blendshape.name}.{work_shape_name}")

        # we need to create a set driven key connection between the work shape and the primary shape
        # print(f"Creating driven key from '{self.work_blendshape.name}.{work_shape_name}' to '{self.blendshape.name}.{shape_name}'")
        cmds.setDrivenKeyframe(f"{self.work_blendshape.name}.{work_shape_name}",
                        currentDriver=f"{self.blendshape.name}.{shape_name}",
                        driverValue=0, value=0)
        cmds.setDrivenKeyframe(f"{self.work_blendshape.name}.{work_shape_name}",
                        currentDriver=f"{self.blendshape.name}.{shape_name}",
                        driverValue=1, value=1)
        # let's get the driving node
        driver = self.work_blendshape.get_weight_driver(work_shape_weight)

        cmds.keyTangent(driver, index =(0, 0), inTangentType="linear", outTangentType="linear")
        cmds.keyTangent(driver, index =(1, 1), inTangentType="linear", outTangentType="linear")
        return driver

    @undoable
    def connect_work_blendshape_weight_to_blendshape_weight(self,work_shape_name: str,
                                                            shape_name: str):
        """
        Connect a work shape to the face control for direct manipulation.
        Parameters:
            work_shape_name (str): The name of the work shape to connect
            shape_name (str): The name of the primary shape to connect to
        """
        # we need to check if there are existing driving nodes
        driver_nodes = self.get_work_shape_driver_nodes(work_shape_name)
        driver_shapes = self.get_work_shape_driver_shapes(work_shape_name)
        if not driver_nodes.get("driver"):
            driver = self._create_work_shape_set_driven_key(work_shape_name, shape_name)
            return
        if shape_name in driver_shapes:
            return # we don't need to create a new driven key if it already exists
        if driver_nodes.get("driver"):
            if driver_nodes.get("average") == None: # we need to add an average node between the existing driver and the new one
                driver_input_connection = cmds.listConnections(f"{driver_nodes['driver']}.input",
                                                               source=True,
                                                               destination=False,
                                                               plugs=True) or []
                
                average_node = cmds.createNode("plusMinusAverage")
                cmds.setAttr(f"{average_node}.operation", 3)
                cmds.connectAttr(driver_input_connection[0], f"{average_node}.input1D[0]")
                cmds.connectAttr(f"{average_node}.output1D",f"{driver_nodes['driver']}.input", force=True)
                driver_nodes["average"] = average_node

            average_node = driver_nodes["average"]
            next_id = attrUtils.get_next_available_index(f"{average_node}.input1D")
            cmds.connectAttr(f"{self.blendshape.name}.{shape_name}", f"{average_node}.input1D[{next_id}]")
            return
        


    def copy_blendshape_weight_map_values(self, blendshape: Blendshape, shape_name: str):
        """
        Copy the weight values of a shape from a given blendshape to be pasted later.
        Parameters:
            blendshape (Blendshape): The blendshape to copy the weight values from
            shape_name (str): The name of the shape to copy the weight values from
        """
        weight = blendshape.get_weight_by_name(shape_name)
        if weight is None:
            raise ValueError(f"Shape '{shape_name}' not found in {blendshape.name}.")
        self.copied_weight_map_values = blendshape.get_weight_map_values(weight.id)

    def paste_blendshape_weight_map_values_to_shape(self,
                                                    blendshape: Blendshape,
                                                    shape_name: str,
                                                    invert: bool = False,
                                                    add: bool = False,
                                                    subtract: bool = False,
                                                    multiply: bool = False
                                                    ):
        """
        Paste the copied weight values to a shape in a given blendshape.
        Parameters:
            blendshape (Blendshape): The blendshape to paste the weight values to
            shape_name (str): The name of the shape to paste the weight values to
        """
        if self.copied_weight_map_values is None:
            raise ValueError("No weight map values have been copied.")
        weight = blendshape.get_weight_by_name(shape_name)
        if weight is None:
            raise ValueError(f"Shape '{shape_name}' not found in {blendshape.name}.")
        if invert:
            inverted_values = 1 - np.array(self.copied_weight_map_values)
            blendshape.set_weight_map_values(weight.id, inverted_values.tolist())
        elif add:
            existing_values = blendshape.get_weight_map_values(weight.id)
            new_values = np.array(existing_values) + np.array(self.copied_weight_map_values)
            blendshape.set_weight_map_values(weight.id, new_values.tolist())
        elif subtract:
            existing_values = blendshape.get_weight_map_values(weight.id)
            new_values = np.array(existing_values) - np.array(self.copied_weight_map_values)
            blendshape.set_weight_map_values(weight.id, new_values.tolist())
        elif multiply:
            existing_values = blendshape.get_weight_map_values(weight.id)
            new_values = np.array(existing_values) * np.array(self.copied_weight_map_values)
            blendshape.set_weight_map_values(weight.id, new_values.tolist())
        else:
            blendshape.set_weight_map_values(weight.id, self.copied_weight_map_values)

    def convert_soft_selection_to_weight_map(self,
                                             blendshape: Blendshape,
                                             shape_name: str):
        """
        Convert the current soft selection to a weight map for a given shape in a blendshape.
        Parameters:
            blendshape (Blendshape): The blendshape containing the shape
            shape_name (str): The name of the shape to convert the soft selection to a weight map for
        """
        # let's make sure that the shape exists in the blendshape
        weights = mayaUtils.get_softselection_values()
        if weights is None:
            raise ValueError("No soft selection found.")
        weight = blendshape.get_weight_by_name(shape_name)
        if weight is None:
            raise ValueError(f"Shape '{shape_name}' not found in {blendshape.name}.")
        blendshape.set_weight_map_values(weight.id, weights)

    def copy_work_weight_map_values(self, shape_name: str):
        """
        Copy the weight values of a shape to be pasted later.
        Parameters:
            shape_name (str): The name of the shape to copy the weight values from
        """
        self.copy_blendshape_weight_map_values(self.work_blendshape, shape_name)


    def paste_work_weight_map_values_to_shape(self, shape_name: str):
        """
        Paste the copied weight values to a shape.
        Parameters:
            shape_name (str): The name of the shape to paste the weight values to
        """
        self.paste_blendshape_weight_map_values_to_shape(self.work_blendshape, shape_name)

    def paste_inverted_work_weight_map_values(self, shape_name: str):
        """
        Paste the copied weight values to a shape with inverted values.
        Parameters:
            shape_name (str): The name of the shape to paste the weight values to
        """
        self.paste_blendshape_weight_map_values_to_shape(self.work_blendshape, shape_name, invert=True)

    def add_work_weight_map_values(self, shape_name: str):
        """
        Paste the copied weight values to a shape by adding them to the existing values.
        Parameters:
            shape_name (str): The name of the shape to paste the weight values to
        """
        self.paste_blendshape_weight_map_values_to_shape(self.work_blendshape, shape_name, add=True)
    
    def subtract_work_weight_map_values(self, shape_name: str):
        """
        Paste the copied weight values to a shape by subtracting them from the existing values.
        Parameters:
            shape_name (str): The name of the shape to paste the weight values to
        """
        self.paste_blendshape_weight_map_values_to_shape(self.work_blendshape, shape_name, subtract=True)

    def convert_soft_selection_to_work_weight_map(self, shape_name: str):
        """
        Convert the current soft selection to a weight map for a given shape in the work blendshape.
        Parameters:
            shape_name (str): The name of the shape to convert the soft selection to a weight map for
        """
        self.convert_soft_selection_to_weight_map(self.work_blendshape, shape_name)

    @undoable
    @timed
    def extract_axis_motion_from_work_shape(self, shape_name: str, axis: str)->str:
        """
        Extract the motion along a specific axis from the work shape's weight map.
        Parameters:
            shape_name (str): The name of the shape to extract the axis motion from
            axis (str): The axis to extract motion from ('x', 'y','z', 'x+', 'y+', 'z+', 'x-', 'y-', 'z-')
        Returns:
            str: The name of the newly created extracted work shape.
        """
        weight = self.work_blendshape.get_weight_by_name(shape_name)
        driver_shapes = self.get_work_shape_driver_shapes(shape_name)
        if weight is None:
            raise ValueError(f"Shape '{shape_name}' not found in {self.work_blendshape.name}.")
        delta = self.work_blendshape.get_target_delta(weight.id)
        extracted_delta = np.zeros_like(delta)
        if axis == 'x':
            extracted_delta[:, 0] = delta[:, 0]
        elif axis == 'y':
            extracted_delta[:, 1] = delta[:, 1]
        elif axis == 'z':
            extracted_delta[:, 2] = delta[:, 2]
        elif axis == 'x+':
            extracted_delta[:, 0] = np.maximum(delta[:, 0], 0)
        elif axis == 'y+':
            extracted_delta[:, 1] = np.maximum(delta[:, 1], 0)
        elif axis == 'z+':
            extracted_delta[:, 2] = np.maximum(delta[:, 2], 0)
        elif axis == 'x-':
            extracted_delta[:, 0] = np.minimum(delta[:, 0], 0)
        elif axis == 'y-':
            extracted_delta[:, 1] = np.minimum(delta[:, 1], 0)
        elif axis == 'z-':
            extracted_delta[:, 2] = np.minimum(delta[:, 2], 0)
        else:
            raise ValueError(f"Invalid axis '{axis}'.")
        delta =  delta - extracted_delta
        
        axis_sign = 'Positive' if axis.endswith('+') else 'Negative' if axis.endswith('-') else ''
        extracted_shape_name = f"{shape_name}_extracted_{axis[0].capitalize()}{axis_sign}"
        extracted_work_shape = self.add_work_shape(extracted_shape_name)
        extracted_weight = self.work_blendshape.get_weight_by_name(extracted_work_shape)

        self.work_blendshape.set_target_delta(weight.id, delta)
        self.work_blendshape.set_target_delta(extracted_weight.id, extracted_delta)

        self.work_blendshape.transfer_weight_map(weight.id, extracted_weight.id)
        self._place_work_shape_after_in_sorting(str(extracted_work_shape), shape_name)
        if driver_shapes:
            for driver_shape in driver_shapes:
                self.connect_work_blendshape_weight_to_blendshape_weight(extracted_work_shape, driver_shape)
        return extracted_work_shape

    @undoable
    @timed
    def combine_work_shapes(self, target_work_shape_name: str, work_shape_names: list):
        """
        Combine multiple source work shapes into a target work shape.

        Parameters:
            target_work_shape_name (str): The name of the target work shape.
            work_shape_names (list): A list of source work shape names to combine into the target.

        Returns:
            None
        """
        all_shapes = work_shape_names + [target_work_shape_name]
        self.apply_masked_weight_maps_to_work_shapes(all_shapes)
        target_weight = self.work_blendshape.get_weight_by_name(target_work_shape_name)
        
        if target_weight is None:
            raise ValueError(f"Target shape '{target_work_shape_name}' not found in {self.work_blendshape.name}.")
        target_delta = self.work_blendshape.get_target_delta(target_weight.id)
        for work_shape_name in work_shape_names:
            source_weight = self.work_blendshape.get_weight_by_name(work_shape_name)
            if source_weight is None:
                raise ValueError(f"Source shape '{work_shape_name}' not found in {self.work_blendshape.name}.")
            source_delta = self.work_blendshape.get_target_delta(source_weight.id)
            target_delta += source_delta
            self.delete_work_shape(work_shape_name)
        self.work_blendshape.set_target_delta(target_weight.id, target_delta)


    @undoable
    @timed
    def apply_masked_weight_maps_to_work_shapes(self, shape_names: list):
        """
        Apply the masked weight maps to the work shapes for the given shape names.
        Parameters:
            shape_names (list): A list of shape names to apply the masked weight maps to
        """
        shapes_weights = []
        for shape_name in shape_names:
            weight = self.work_blendshape.get_weight_by_name(shape_name)
            if weight is None:
               continue
            shapes_weights.append(weight)
        if not shapes_weights:
            return
        temp_weight_filter_mesh = self.duplicate_base_mesh_neutral_state("temp_weight_filter_mesh")
        temp_filter_blendshape_name = cmds.blendShape(temp_weight_filter_mesh, name="temp_filter_blendshape")[0]
        temp_filter_blendshape = Blendshape(temp_filter_blendshape_name)
        for shapes_weight in shapes_weights:
            weight = temp_filter_blendshape.add_target(shapes_weight)
            self.work_blendshape.connect_target_to_blendshape_target(shapes_weight.id,
                                                                     temp_filter_blendshape_name,
                                                                     weight.id)
            self.work_blendshape.transfer_weight_map(shapes_weight.id,
                                                     weight.id,
                                                     temp_filter_blendshape_name,)
            temp_filter_blendshape.set_weight_value(weight, 1.0)
            dup = cmds.duplicate(temp_weight_filter_mesh, name=f"dup_{shapes_weight}", f=True)[0]
            self.work_blendshape.connect_mesh_to_target(shapes_weight.id, dup)
            
            cmds.delete(dup)
            temp_filter_blendshape.remove_target(weight)
        self.clear_work_weights_map_values(shapes_weights)
        cmds.delete(temp_weight_filter_mesh)


    
    @undoable
    @timed
    def clear_work_weights_map_values(self, shape_names: list):
        """
        Clear the weight map values of the given shapes by setting them all to 1.0.
        Parameters:
            shape_names (list): A list of shape names to clear the weight values for
        """
        # add a temp workshape
        num_vertices = cmds.polyEvaluate(self.base_mesh, vertex=True)
        zero_values = [1.0] * num_vertices
        for shape_name in shape_names:
            weight = self.work_blendshape.get_weight_by_name(shape_name)
            if weight is None:
                raise ValueError(f"Shape '{shape_name}' not found in {self.work_blendshape.name}.")
            self.work_blendshape.set_weight_map_values(weight.id, zero_values)

    def normalize_shapes_weight_map_values(self, blendshape: Blendshape, shape_names: list):
        """
        Normalize the given shapes so each nonzero per-vertex weight sum is 1.0.
        Parameters:
            blendshape (Blendshape): The blendshape to normalize the weight values for
            shape_names (list): A list of shape names to normalize the weight values for
        """
        if not shape_names:
            return

        if blendshape is None:
            raise ValueError("Blendshape not found.")
        unique_shape_names = []
        seen = set()
        for shape_name in shape_names:
            key = str(shape_name)
            if not key or key in seen:
                continue
            seen.add(key)
            unique_shape_names.append(key)

        if not unique_shape_names:
            return

        weights = []
        maps = []
        for shape_name in unique_shape_names:
            weight = blendshape.get_weight_by_name(shape_name)
            if weight is None:
                raise ValueError(f"Shape '{shape_name}' not found in {blendshape.name}.")
            weights.append(weight)
            maps.append(np.asarray(blendshape.get_weight_map_values(weight.id), dtype=np.float64))

        stacked_maps = np.vstack(maps)
        per_vertex_sum = stacked_maps.sum(axis=0)
        scale = np.divide(
            1.0,
            per_vertex_sum,
            out=np.ones_like(per_vertex_sum),
            where=per_vertex_sum != 0.0,
        )
        normalized_maps = stacked_maps * scale

        for weight, normalized_values in zip(weights, normalized_maps):
            blendshape.set_weight_map_values(weight.id, normalized_values.tolist())

    def normalize_work_weight_map_values(self, shape_names: list):
        """
        Normalize the weight values of the given shapes so that the maximum value of the sum of all weight value for each vertex is always 1.0.
        Parameters:
            shape_names (list): A list of shape names to normalize the weight values for
        """
        self.normalize_shapes_weight_map_values(self.work_blendshape, shape_names)

    def paste_work_weight_map_values(self, shape_name: str):
        """
        Paste the copied weight values to a shape.
        Parameters:
            shape_name (str): The name of the shape to paste the weight values to
        """
        if self.copied_weight_map_values is None:
            raise ValueError("No weight map values have been copied.")
        weight = self.work_blendshape.get_weight_by_name(shape_name)
        if weight is None:
            raise ValueError(f"Shape '{shape_name}' not found in {self.work_blendshape.name}.")
        self.work_blendshape.set_weight_map_values(weight.id, self.copied_weight_map_values)

    def set_shape_pose(self, shape: Shape, keep_existing: bool = False):
        """
        Set the pose of the rig based on the Shape.values.
        Parameters:
            shape (Shape): The shape to set the pose for
            keep_existing (bool): Whether to keep the existing pose or zero out before setting the new pose
        """
        if not keep_existing:
            self.zero_out()
        #print(f"Setting pose for shape {shape}")
        
        for parent, value in zip(shape.parents, shape.values):
            # print(f"    Setting {parent} to {value}")
            primary = parent.primaries[0]
            try:
                cmds.setAttr(f"{self.face_ctrl}.{primary}", value)
            except Exception as e:
                print(f"Failed to set attribute {self.face_ctrl}.{primary} to {value}: {e}")

    @pause_shape_editor
    @disable_viewport_update
    @undoable
    def remove_shapes(self, shape_names: list):
        """
        Remove the selected shapes from the Blue Steel rig.
        Parameters:
            shape_names (list): A list of shape names to remove
        """
        self.sync_network()
        shapes_to_remove = ShapeList([], self.separator)
        for shape_name in shape_names:
            shape = self.network.get_shape(shape_name)
            if shape is None:
                continue
            # we need to check if this shape is a primary or an inbetween shape
            if shape.type in ["PrimaryShape", "InbetweenShape"]:
                descendants = self.get_related_shapes_downstream(shape)
                if descendants:
                    shapes_to_remove.extend(descendants)
            shapes_to_remove.append(shape)
        print(f"Removing shapes: {shapes_to_remove}")
        
        # we also need to remove the shapes from the locked shapes set if they are in it to avoid issues with the connections removal
        for shape in shapes_to_remove:
            if shape in self.locked_shapes:
                self.remove_shape_from_locked_shapes(shape)
        # we need to sort by insertion and reverse it so we remove the children first
        shapes_to_remove = shapes_to_remove.sort_for_insertion()[::-1]
        # Now we can remove the shapes
        primaries_to_value_update = ShapeList([], self.separator)
        removed_primaries = []
        for shape in shapes_to_remove:
            w = self.blendshape.get_weight_by_name(shape)
            if w is None:
                continue
            self.network.remove_shape(shape)
            if shape.type == "PrimaryShape":
                # we need to remove the binding to the primary shape
                ctrl_attr = f"{self.face_ctrl}.{shape}"
                self.container.unbind_attribute(ctrl_attr)
                attrUtils.remove_attribute(self.face_ctrl, shape)
                attrUtils.remove_attribute(self.split_attr_grp, shape)
                removed_primaries.append(str(shape))
            else:
                # we need to remove the input connections to the remapValue or combinationShape nodes
                # of the inbetween combo and combo inbetween shapes
                driver = self.blendshape.get_weight_driver(w)
                if driver:
                    cmds.delete(driver)
                # if this is an inbetween we need to store the primary to update the remap nodes later
                if shape.type == "InbetweenShape":
                    primary = self.network.get_shape(shape.primaries[0])
                    if primary not in shapes_to_remove:
                        primaries_to_value_update.append(primary)
            # we need to remove the parent directory.
            parent_dir = self.blendshape.get_weight_parent_directory(w)
            # print("Parent dir:", parent_dir)
            self.blendshape.remove_target(w)
            if parent_dir.index !=0: # we cannot remove the root directory
                # print("Removing parent dir:", parent_dir)
                self.blendshape.remove_target_dir(parent_dir)
            if VERBOSE:
                print(f"Removed {shape.type} shape {shape}")
        # now we need to update the remapValue nodes for the primaries that had inbetweens removed
        for primary in primaries_to_value_update:
            self.update_remap_nodes_values(primary)
        if removed_primaries:
            self._remove_primaries_from_face_ctrl_sorting(removed_primaries)
        return shapes_to_remove


    @undoable
    def rename_primary_shape(self, old_name: str, new_name: str):
        """
        Rename a primary shape in the Blue Steel rig.
        Parameters:
            old_name (str): The old name of the primary shape
            new_name (str): The new name of the primary shape
        """
        self.sync_network()
        shape = self.network.get_shape(old_name)
        if shape is None:
            raise ValueError(f"Shape '{old_name}' not found in the network.")
        if shape.type != "PrimaryShape":
            raise ValueError(f"Shape '{old_name}' is not a primary shape.")
        # we need to get all the descendants of this primary shape
        descendants = self.get_related_shapes_downstream(shape).sort_for_insertion()
        # renaming the primary shape
        for child_shape in descendants:
            weight = self.blendshape.get_weight_by_name(child_shape)
            # we need to get the parent group of the shape
            if weight is None:
                raise ValueError(f"Weight for shape '{child_shape}' not found in blendshape.")
            parent_dir = self.blendshape.get_weight_parent_directory(weight)
            # we need to get the driver node too
            driver_node = self.blendshape.get_weight_driver(weight)
            # we need to go through each sub shape and check if it or its primary matches the shape name
            shape_parts = child_shape.parents
            renamed_tokens = []
            for i in range(len(shape_parts)):
                token = shape_parts[i]
                primary = token.primaries[0]
                if primary == old_name:
                    # we need to rename this parent
                    new_token = token.replace(old_name, new_name, 1)
                    renamed_tokens.append(new_token)
                else:
                    renamed_tokens.append(token)
            # the new name is the combination of all the parents
            new_name_full = self.separator.join(sorted(renamed_tokens))

            self.blendshape.rename_weight(child_shape, new_name_full)
            self.blendshape.rename_target_dir(parent_dir, new_name_full)
            if driver_node:
                if cmds.nodeType(driver_node) in ["remapValue", "combinationShape"]:
                    new_driver_node_name = driver_node.replace(old_name, new_name, 1)
                    cmds.rename(driver_node, new_driver_node_name)
            # let's add the shape to the network with the new name
            # print(f"Creating new shape in network: {new_name_full}")
            new_shape = self.network.create_shape(new_name_full)
            new_shape.muted = child_shape.muted
            self.network.add_shape(new_shape)
        # now  we need to remove all the old shapes from the network in inverse order
        for child_shape in reversed(descendants):
            self.network.remove_shape(child_shape)
            
        # we need to rename the attribute on the control
        if cmds.objExists(self.face_ctrl):
            self.container.unbind_attribute(f"{self.face_ctrl}.{old_name}")
            attrUtils.rename_attribute(self.face_ctrl, old_name, new_name)
            self.container.bind_attribute(f"{self.face_ctrl}.{new_name}")
        # finally we need to update the shape in the network
        self.sync_network()
        self._rename_primary_in_face_ctrl_sorting(old_name, new_name)


    def commit_shape(self, shape_name: str, mesh: str, invert_shape: bool = True):
        """
        Commit a single shape to the Blue Steel rig.
        Parameters:
            shape_name (str): The name of the shape to commit
            mesh (str): The mesh to commit the shape from
        Returns:
            None
        """
        if not cmds.objExists(mesh):
            mesh = self.base_mesh
        shape = self.network.create_shape(shape_name)
        # check if the shape is valid
        if shape.type == "InvalidShape":
            return None
        # next_shape_type = sorted_shapes[i+1].type if i < len(sorted_shapes)-1 else None
        # we need to check what kind of shape it is and if it needs to be extracted
        if shape.type == "PrimaryShape":
            self.add_primary_shape(mesh=mesh,
                                   shape=shape,
                                   invert_shape=invert_shape)
        elif shape.type == "InbetweenShape":
            # setting the pose of the rig to the inbetween shape
            self.add_inbetween_shape(mesh=mesh,
                                     shape=shape,
                                     invert_shape=invert_shape)
        elif shape.type in ["ComboShape", "ComboInbetweenShape"]:
            self.add_combo_shape(mesh=mesh, shape=shape, invert_shape=invert_shape)
        return shape

    def add_empty_at_current_pose(self):
        """
        Add an empty delta shape at the current pose.
        """
        pose_name = self.get_active_state_name()
        if not pose_name:
            raise ValueError("No active state found on the control to add the empty delta shape to.")
        if pose_name in self.network._shapes:
            raise ValueError(f"Shape '{pose_name}' already exists in the network.")
        mesh = self.base_mesh
        self._commit_batch_shapes_with_progress_bar({pose_name: mesh})
        self.reset_delta_for_shapes([pose_name])

        return pose_name

    def add_empty_primary_shape(self, shape_name: str)->Shape:
        """
        Add an empty primary shape to the rig. An empty primary shape is a shape with no delta,
        it will be used as a placeholder for the primary shapes that will be added later.
        Parameters:
            shape_name (str): The name of the shape to add
        Returns:
            Shape: The added primary shape
        """
        # let's try to find a valid mesh in the selection
        mesh = self.base_mesh
        if self.blendshape is None:
            raise ValueError("Main blendshape not found.")
        if shape_name not in self.network._shapes:
            shape = self.network.create_shape(shape_name)
            if shape.type != "PrimaryShape":
                raise ValueError(f"Shape Name '{shape_name}' is not a valid primary shape name.")
            self.add_primary_shape(mesh, shape)
            # if the mesh is the base mesh that means that we are adding a shape with no delta, we need to reset the delta of this shape to avoid any issues with the remap nodes
            self.reset_delta_for_shapes([shape_name])
            self.reoreder_face_ctrl_attributes()
        else:
            raise ValueError(f"Shape '{shape_name}' already exists in the network.")
        return shape
    
    def add_new_inbetween_shape(self, shape_name: str)->Shape:
        """
        Add an empty inbetween shape to the Blue Steel rig. An empty inbetween shape is a shape with no delta, it will be used as a placeholder for the inbetween shapes that will be added later.
        Parameters:
            shape_name (str): The name of the inbetween shape to add
        Returns:
            Shape: The added inbetween shape
        """
        shape = self.network.create_shape(shape_name)
        if shape.type != "InbetweenShape":
            raise ValueError(f"Shape Name '{shape_name}' is not a valid inbetween shape name.")
        self.add_inbetween_shape(None, shape)
        return shape

    def _commit_batch_shapes_with_progress_bar(self,
                                               shapes_dict: dict, 
                                               progress_bar_message: str = "Committing {0} shapes..."):
        """
        Internal method to commit a batch of shapes with a progress bar.
        Parameters:
            shapes_dict (dict): A dictionary of shape names and their corresponding meshes
        Returns:
            None
        """
         # --- Start the progress bar ---
        gMainProgressBar = mel.eval('$tmp = $gMainProgressBar')
        sorted_shapes = utilities.sort_for_insertion(list(shapes_dict.keys()), self.separator)
        total_shapes = len(sorted_shapes)

        cmds.progressBar(gMainProgressBar, edit=True,
                        beginProgress=True,
                        isInterruptable=True,
                        status=progress_bar_message.format(total_shapes),
                        maxValue=total_shapes)
        try:
            for shape_name in sorted_shapes:
                mesh = shapes_dict[shape_name]
                self.commit_shape(shape_name, mesh)
                cmds.progressBar(gMainProgressBar,
                        edit=True,
                        step=1,
                        status=f'Adding shape: {shape_name}...')
        except Exception as e:
            cmds.warning(f"An error occurred while committing shapes: {e}")
        finally:
            cmds.progressBar(gMainProgressBar, edit=True, endProgress=True)
            return True

    def get_shape_editor_panel(self):
        """
        Get the shape editor panel if it exists.
        Returns:
            str: The name of the shape editor panel, or None if it doesn't exist
        """
        controls = cmds.lsUI(type="workspaceControl")
        for c in controls:
            if "shapePanel" in c:
                return c
        return None

    @pause_shape_editor
    @undoable
    def commit_shapes(self, selected: list):
        """
        Commit the selected shapes to the Blue Steel rig.
        Parameters:
            selected (list): A list of selected meshes to commit
        Returns:
            None
        """
        start = time.time()
        # we need to sync the network first
        self.sync_network()
        # let's check if there is any muted shape.
        if self.get_muted_shapes():
            result = cmds.confirmDialog(title='Muted Shapes Detected',
                                            message=f'The network contains muted shapes. Do you want to continue? Muted shapes can affect the newly committed shapes.',
                                            button = ['Unmute All','Continue','Cancel'],
                                            defaultButton='Unmute All',
                                            cancelButton='Cancel',
                                            dismissString='Cancel')
            if result == 'Cancel':
                raise ValueError(f"Operation cancelled by the user. No shapes have been committed.")
            elif result == 'Unmute All':
                self.unmute_all_shapes()


        # let's create the shapes instances
        valid_meshes = {}
        invalid_shapes = []
        skip_all_locked = False
        related_downstream_shapes = set()
        self.disable_all_deformers()
        try:
            for mesh in selected:
                shape_name = mesh.split("|")[-1]
                if utilities.is_valid(shape_name, self.separator):
                    related_downstream_shapes.update(self.get_related_shapes_downstream(shape_name))
                    if shape_name in self.locked_shapes:
                        # we need a prompt to ask the user if they want to unlock the shape and continue or skip this shape
                        if skip_all_locked == True:
                            continue
                        result = cmds.confirmDialog(title='Locked Shape Detected',
                                                message=f'Shape "{shape_name}" is locked. Do you want to unlock it and continue?',
                                                button=['Unlock', 'Skip', 'Unlock All', 'Skip All', 'Cancel'],
                                                defaultButton='Unlock',
                                                cancelButton='Cancel',
                                                dismissString='Cancel')
                        if result == 'Unlock':
                            self.unlock_shape(shape_name)
                        elif result == 'Cancel':
                            raise ValueError(f"Operation cancelled by the user. No shapes have been committed.")
                        elif result == 'Unlock All':
                            self.unlock_all_shapes()
                        elif result == 'Skip All':
                            skip_all_locked = True
                        else:
                            continue
                    valid_meshes[shape_name] = mesh
                else:
                    print(f"Invalid shape name: {shape_name}. Skipping mesh: {mesh}")
                    invalid_shapes.append(mesh)

            related_downstream_locked_shapes = related_downstream_shapes.intersection(self.locked_shapes)
            extracted_locked_meshes = None
            extraction_group = None
            if related_downstream_locked_shapes:
                extraction_group, extracted_locked_meshes = self.extract_shapes_to_mesh(related_downstream_locked_shapes)

            # we need to get the downstream shapes for the selected shapes.
            # close the shape editor if it's open
            if not valid_meshes:
                raise ValueError("No valid shapes to commit. Please check the selected meshes and ensure they have valid names.")

            self._commit_batch_shapes_with_progress_bar(valid_meshes, progress_bar_message="Committing {0} shapes...")
            # after all shapes have been added we need to update the remap nodes for the primaries that had new inbetweens added
            # now we need to commit the locked
            if extracted_locked_meshes:
                self._commit_batch_shapes_with_progress_bar(extracted_locked_meshes, progress_bar_message="Restoring locked {0} shapes...")
                if extraction_group:
                    cmds.delete(extraction_group)
            if TIMED:
                print(f"Finished committing {len(valid_meshes)} shapes on {len(selected)} Restored: {len(extracted_locked_meshes) if extracted_locked_meshes else 0} locked shapes in {time.time() - start:.2f} seconds.")
            cmds.select(clear=True)
            cmds.select(self.container.name, replace=True)
        except Exception as e:
            print("="*60)
            print(f"Error committing shape selected meshes:")
            traceback.print_exc()
            print("="*60)
        finally:
            if invalid_shapes:
                cmds.warning(f"Could not commit the following shapes because the naming was invalid: {', '.join(set(invalid_shapes))}")
            self.enable_all_deformers()
            if self.face_ctrl_needs_reordering:
                self.reoreder_face_ctrl_attributes()
            return invalid_shapes

    @undoable
    def rename_work_shape(self, old_name: str, new_name: str):
        """
        Rename a work shape in the Blue Steel rig.
        Parameters:
            old_name (str): The old name of the work shape
            new_name (str): The new name of the work shape
        """
        if self.work_blendshape is None:
            raise ValueError("Work blendshape not found.")
        if old_name == new_name:
            return
        if new_name in self.work_blendshape.get_weights():
            raise ValueError(f"Work shape '{new_name}' already exists in blendshape.")       
        weight = self.work_blendshape.get_weight_by_name(old_name)
        if weight is None:
            raise ValueError(f"Work shape '{old_name}' not found in blendshape.")
        parent_dir = self.work_blendshape.get_weight_parent_directory(weight)
        if parent_dir is None:
            raise ValueError(f"Parent directory for work shape '{old_name}' not found.")
        driver_nodes = self.get_work_shape_driver_nodes(old_name)
        self.work_blendshape.rename_weight(old_name, new_name)
        self.work_blendshape.rename_target_dir(parent_dir, new_name)
        if driver_nodes.get("driver"):
            for driver_key in driver_nodes:
                driver_node = driver_nodes[driver_key]
                new_driver_node_name = driver_node.replace(old_name, new_name)
                cmds.rename(driver_node, new_driver_node_name)
        self._rename_work_shape_in_sorting(old_name, new_name)

    def set_work_shape_editable(self, shape_name: str):
        """
        Set the editability of a work shape by muting or unmuting its parent directory.
        Parameters:
            shape_name (str): The name of the work shape
            editable (bool): Whether the work shape should be editable
        """
        weight = self.work_blendshape.get_weight_by_name(shape_name)
        if weight is None:
            raise ValueError(f"Work shape '{shape_name}' not found in blendshape.")
        self.work_blendshape.set_sculpt_target_index(weight.id)

    @undoable
    def add_work_shape(self, name = "WorkShape", target_object=None)->str:
        """
        Will create a new work shape in the work blendshape node.
        Returns:
            str: The name of the new work shape
        """
        if self.work_blendshape is None:
            raise ValueError("Work blendshape not found.")
        work_shape_name = self.work_blendshape.generate_unique_weight_name(name)
        # we need to add a target directory for the work shape
        mute_dir = self.work_blendshape.add_target_dir(work_shape_name)
        multi_dir = self.work_blendshape.add_target_dir(f"{work_shape_name}_multi")
        self.work_blendshape.set_target_dir_parent(multi_dir, mute_dir)
        weight = self.work_blendshape.add_target(work_shape_name, target_object=target_object)
        self.work_blendshape.set_weight_parent_directory(weight, multi_dir)
        self.work_blendshape.set_weight_value(weight, 1.0)
        self.set_work_shape_editable(work_shape_name)
        self._add_work_shape_to_sorting(work_shape_name)
        return weight

    @undoable
    def duplicate_work_shape(self, shape_name: str)->str:
        """
        Duplicate a work shape in the work blendshape node.
        Parameters:
            shape_name (str): The name of the work shape to duplicate
        Returns:
            str: The name of the new duplicated work shape
        """
        if self.work_blendshape is None:
            raise ValueError("Work blendshape not found.")
        weight = self.work_blendshape.get_weight_by_name(shape_name)
        if weight is None:
            raise ValueError(f"Work shape '{shape_name}' not found in blendshape.")
        new_shape_name = f"{shape_name}_copy"
        duplicated_weight = self.add_work_shape(new_shape_name)
        # we need to copy the delta from the original shape to the duplicated shape
        self.work_blendshape.transfer_weight_map(weight.id, duplicated_weight.id)
        deltas = self.work_blendshape.get_target_delta(weight.id)
        self.work_blendshape.set_target_delta(duplicated_weight.id, deltas)
        return duplicated_weight

    def set_work_target_weight_paint_mode(self, weight_name: str) -> int:
        """Enter paint mode for one work blendshape target and return its target id."""
        print(f"Setting work target weight paint mode for '{weight_name}'...")
        if self.work_blendshape is None:
            raise ValueError("Work blendshape not found.")
        sculpt_weight = self.work_blendshape.get_weight_by_name(weight_name)
        if sculpt_weight is None:
            raise ValueError(f"Work shape '{weight_name}' not found in work blendshape.")
        self.work_blendshape.set_target_weight_paint_mode(sculpt_weight)
        return int(sculpt_weight.id)

    def set_work_target_mask_paint_mode(self, weight_name: str) -> int:
        """Enter paint mode for one work blendshape target and return its target id."""
        print(f"Setting work target mask paint mode for weight: {weight_name}")
        if self.work_blendshape is None:
            raise ValueError("Work blendshape not found.")
        sculpt_weight = self.work_blendshape.get_weight_by_name(weight_name)
        if sculpt_weight is None:
            raise ValueError(f"Work shape '{weight_name}' not found in work blendshape.")
        self.work_blendshape.set_target_mask_paint_mode(sculpt_weight.id)
        return int(sculpt_weight.id)

    def get_work_shape_muted_state(self, shape_name: str)->bool:
        """
        Get the muted state of a work shape.
        Parameters:
            shape_name (str): The name of the work shape
        Returns:
            bool: The muted state of the work shape
        """
        if self.work_blendshape is None:
            raise ValueError("Work blendshape not found.")
        weight = self.work_blendshape.get_weight_by_name(shape_name)
        if weight is None:
            raise ValueError(f"Work shape '{shape_name}' not found in work blendshape.")
        parent_dir = self.work_blendshape.get_weight_parent_directory(weight)
        mute_dir = parent_dir
        while True:
            parent_dir = self.work_blendshape.get_target_dir_parent(mute_dir)
            if parent_dir is None or parent_dir.index == 0:
                break
            mute_dir = parent_dir
        mute_dir_value = self.work_blendshape.get_target_dir_weight_value(mute_dir)
        return bool(mute_dir_value == 0)

    def disable_all_deformers(self):
        """
        Disable all deformers that can affect the shape extraction 
        or commit of shapes excluding the main blendshape.
        Returns:
            dict: A dictionary of deformer names and their original envelope or nodeState values
        """
        deformers = self.get_deformers()
        deformers_node_states = dict()
        for deformer in deformers:
            # we need to check if there is a nodeState attribute on the deformer and if it's not 0 we need to set it to 0 and store the original value to restore it later
            if cmds.attributeQuery("nodeState", node=deformer, exists=True):
                if deformer == self.blendshape.name:
                    continue
                if self.skin_cluster is not None and deformer == self.skin_cluster.name:
                    continue
                node_state_value = cmds.getAttr(f"{deformer}.nodeState")
                try:
                    cmds.setAttr(f"{deformer}.nodeState", 1)
                    deformers_node_states[deformer] = node_state_value
                except Exception as e:
                    print(f"Warning: Could not set nodeState for deformer '{deformer}'. Error: {e}")
        self.deformers_node_states = deformers_node_states

    def enable_all_deformers(self):
        """
        Restore the original envelope or nodeState values of the deformers that were disabled for shape extraction or commit.
        """
        for deformer, node_state in self.deformers_node_states.items():
            #print(f"Restoring nodeState for deformer '{deformer}' to {node_state}.")
            try:
                cmds.setAttr(f"{deformer}.nodeState", node_state)
            except Exception as e:
                print(f"Warning: Could not restore nodeState for deformer '{deformer}'. Error: {e}")
        self.deformers_node_states = {}

    @undoable
    def extract_shapes_to_mesh(self, shape_names: list):
        """
        Create an extration mesh, set the pose for each shape and duplicate the extraction mesh with the
        shape name.
        Parameters:
            shape_names (list): A list of shapes to extract
        Returns:
             dict: A dictionary of shape names and their corresponding extracted mesh names
        """
        self.disable_all_deformers()
        extracted_meshes = {}
        extraction_mesh = self.base_mesh
        extraction_group = cmds.createNode("transform", name=f"{self.editor_base_name}_extractedShapes_GRP")
        for shape_name in shape_names:
            shape = self.network.get_shape(shape_name)
            if shape is None:
                print(f"Warning: Shape '{shape_name}' not found in the network. Skipping extraction.")
                continue
            self.set_shape_pose(shape)
            # we need to duplicate the extraction mesh with the shape name
            extracted_shape_mesh = cmds.duplicate(extraction_mesh, name=shape_name)[0]
            # we need to unlock the transform attributes of the extracted shape mesh to avoid issues with the parent constraint
            for axis in "XYZ":
                for attr in ["translate", "rotate", "scale"]:
                    attr_name = f"{attr}{axis}"
                    if cmds.attributeQuery(attr_name, node=extracted_shape_mesh, exists=True):
                        if cmds.getAttr(f"{extracted_shape_mesh}.{attr_name}", lock=True):
                            cmds.setAttr(f"{extracted_shape_mesh}.{attr_name}", lock=False)
            parented = cmds.parent(extracted_shape_mesh, extraction_group)[0] #making sure name does not change
            if parented.split("|")[-1] != shape_name:
                extracted_shape_mesh = cmds.rename(parented, shape_name)
            extracted_meshes[shape_name] = extracted_shape_mesh
        # restore the original envelope values
        self.enable_all_deformers()
        return extraction_group, extracted_meshes
    
    #############################################################################################
    # Export Import
    #############################################################################################
    @staticmethod
    def import_obj(import_path:str):
        """
        Import a shape from an OBJ file into the Blue Steel rig.
        Parameters:
            import_path (str): The path to the OBJ file to import
        Returns:
            str: The name of the imported shape
        """
        if not os.path.isfile(import_path):
            raise ValueError(f"Import path '{import_path}' is not a valid file.")
        # Get a set of all top-level nodes (assemblies) currently in the scene
        before_import = set(cmds.ls(assemblies=True))
        # Store original stdout and stderr
        original_stdout = sys.stdout
        original_stderr = sys.stderr
        # importing the OBJ file
        try:
            with open(os.devnull, 'w') as f:
                sys.stdout = f
                sys.stderr = f
            cmds.file(import_path,
                    i=True,
                    type="OBJ",
                    options="mo=0;lo=1;ptgroups=0;materials=0;smoothing=0;normals=1",
                    pr=True,
                    loadReferenceDepth="all")
        except Exception as e:
            return []
        finally:
            # Restore original stdout and stderr
            sys.stdout = original_stdout
            sys.stderr = original_stderr
        # Get a set of all top-level nodes after the import
        after_import = set(cmds.ls(assemblies=True))

        # The difference between the 'after' and 'before' sets is the new objects
        imported_objects = after_import.difference(before_import)
        # filter all the transforms that have mesh shapes
        imported_meshes = []
        for obj in imported_objects:
            shapes = cmds.listRelatives(obj, shapes=True, fullPath=True) or []
            for shape in shapes:
                if cmds.nodeType(shape) == "mesh":
                    imported_meshes.append(obj)
                    break
        if len(imported_meshes) != 1:
            raise ValueError(f"Expected one mesh to be imported from '{import_path}', but found {len(imported_meshes)}.")    
        
        return imported_meshes[0]

    @pause_shape_editor
    @undoable
    def import_objs(self, import_directory: str,):
        """
        Import shapes from OBJ files into the Blue Steel rig.
        Parameters:
            import_directory (str): The directory containing OBJ files to import
        Returns:
            list: A list of invalid file paths that could not be imported
        """
        invalid_files = []
        # getting all the OBJ files in the directory
        obj_files = [f for f in os.listdir(import_directory) if f.endswith(".obj")]

        # getting the shape names from the file names
        sorted_obj_files = dict()
        for obj_file in obj_files:
            shape_name = obj_file.split(".")[0]
            if utilities.is_valid(shape_name, self.separator):
                # print(f"Importing shape from file: {obj_file} as shape: {shape_name}")
                sorted_obj_files[shape_name] = os.path.join(import_directory, obj_file)
            else:
                print(f"Warning: File '{obj_file}' has an invalid shape name '{shape_name}'. Skipping import.")
                invalid_files.append(os.path.join(import_directory, obj_file))
        sorted_shape_names = utilities.sort_for_insertion(list(sorted_obj_files.keys()), self.separator)
        # we need to import the neutral shape first
        neutral_path = sorted_obj_files.get("neutral", None)
        if neutral_path is None:
            raise ValueError("Neutral shape not found in the import directory.")
        # importing the neutral shape
        neutral_mesh = self.import_obj(neutral_path)
        if neutral_mesh != "neutral":
            neutral_mesh = cmds.rename(neutral_mesh, "neutral")
        delta = None

        base_mesh = self.base_mesh
        if base_mesh is None:
            raise ValueError("Base mesh not found in the editor.")
        # compare the points of the neutral shape with the base mesh
        neutral_points = mayaUtils.get_mesh_raw_points(neutral_mesh)
        base_points = self.blendshape.get_base_points()
        # check first if the vert counts are the same
        if neutral_points.shape[0] != base_points.shape[0]:
            raise ValueError("Neutral shape vertex count does not match base mesh vertex count.")
        if not np.allclose(neutral_points, base_points, rtol=1e-05, atol=1e-08):
            # we need to find the difference and apply that to the imported shapes
            delta = neutral_points - base_points
        # we don't need the neutral mesh anymore
        cmds.delete(neutral_mesh)
        # Get the main progress bar control name
        gMainProgressBar = mel.eval('$tmp = $gMainProgressBar')
        total_shapes = len(sorted_shape_names)
        # --- Start the progress bar ---
        cmds.progressBar(gMainProgressBar, edit=True,
                        beginProgress=True,
                        isInterruptable=True,
                        status=f'Processing {total_shapes} shapes...',
                        maxValue=total_shapes)
        try:
            for shape in sorted_shape_names:
                cmds.progressBar(gMainProgressBar,
                                 edit=True,
                                 step=1,
                                 status=f'Importing shape: {shape}...')
                if shape == "neutral":
                    continue
                import_path = sorted_obj_files[shape]
                
                imported_mesh = self.import_obj(import_path)
                if imported_mesh != shape:
                    # print(f"Renaming imported mesh '{imported_mesh}' to '{shape}'")
                    imported_mesh = cmds.rename(imported_mesh, shape)
                # adding the delta if it exists
                if delta is not None:
                    # apply the delta to the imported mesh
                    imported_points = mayaUtils.get_mesh_raw_points(imported_mesh)
                    if imported_points.shape[0] != delta.shape[0]:
                        raise ValueError(f"Imported shape '{shape}' vertex count does not match base mesh vertex count.")
                    new_points = imported_points - delta
                    mayaUtils.set_mesh_raw_points(imported_mesh, new_points)
                self.commit_shape(shape, imported_mesh)

                cmds.delete(imported_mesh)            
        except Exception as e:
            print("="*60)
            print(f"Error importing shape '{shape}':")
            traceback.print_exc()
            print("="*60)
        # --- End the progress bar ---
        finally:
            cmds.progressBar(gMainProgressBar, edit=True, endProgress=True)
            # refreshing the viewport to remove the progress bar artifacts
            cmds.refresh(force=True)

    @staticmethod
    def _connect_mesh_to_blendshape(mesh_name: str, blendshape_node: str):
        """
        Create the necessary connections between a mesh and a blendshape node.

        Parameters:
            mesh_name (str): The name of the mesh node.
            blendshape_node (str): The blendshape node to connect to.

        Returns:
            None
        """
        # create a temporary blendshape we will use to replace the original connections
        temp_blendshape_name = f"{mesh_name.split('|')[-1]}_tempBlendshape"
        temp_blendshape = cmds.blendShape(mesh_name, name=temp_blendshape_name)[0]
        orig_plug =  cmds.listConnections(f"{temp_blendshape}.originalGeometry[0]", plugs=True)[0]
        input_geometry_plug = cmds.listConnections(f"{temp_blendshape}.input[0].inputGeometry", plugs=True)[0]
        out_mesh_plug = cmds.listConnections(f"{temp_blendshape}.outputGeometry[0]", plugs=True)[0]

        # now we can replace the connections from the temporary blendshape to the original blendshape node
        cmds.connectAttr(orig_plug, f"{blendshape_node}.originalGeometry[0]", force=True)
        cmds.connectAttr(input_geometry_plug, f"{blendshape_node}.input[0].inputGeometry", force=True)
        cmds.connectAttr(f"{blendshape_node}.outputGeometry[0]", out_mesh_plug, force=True)

        # finally we can delete the temporary blendshape as it is no longer needed
        cmds.delete(temp_blendshape)

    def update_base_mesh(self, new_base_mesh: str):
        """
        Update the base mesh of the editor.

        Parameters:
            new_base_mesh (str): The name of the new base mesh to use.

        Returns:
            None
        """
        if not cmds.objExists(new_base_mesh):
            raise ValueError(f"Mesh '{new_base_mesh}' does not exist.")
        source_mesh = new_base_mesh
        target_mesh = self.base_mesh
        source_num_vertices = cmds.polyEvaluate (source_mesh, vertex=True)
        target_num_vertices = cmds.polyEvaluate (target_mesh, vertex=True)
        if source_num_vertices != target_num_vertices:
            cmds.warning (f"Source mesh has {source_num_vertices} vertices, but target mesh has {target_num_vertices} vertices. Please select meshes with the same number of vertices.")
            return
        # check if the target mesh has an intermediate object, if it does, we will update the intermediate object, if it doesn't, we will create an intermediate object and connect it to the target mesh
        target_shapes = cmds.listRelatives (target_mesh, shapes=True, fullPath=True)
        intermediate_objects = []
        for shape in target_shapes:
            if cmds.objectType (shape) == "mesh" and cmds.getAttr (f"{shape}.intermediateObject"):
                intermediate_objects.append(shape)
        if not intermediate_objects:
            raise RuntimeError (f"Target mesh {target_mesh} has no intermediate object. Please create an intermediate object for the target mesh and try again.")
        for intermediate_object in intermediate_objects:
            cmds.setAttr (f"{intermediate_object}.intermediateObject", False)
            cmds.blendShape (source_mesh, intermediate_object, weight=(0, 1.0))  
            cmds.delete (intermediate_object, ch=True)
            cmds.setAttr (f"{intermediate_object}.intermediateObject", True)


    def create_editor_from_proxy_mesh(self, proxy_mesh: str)->str:
        """
        Create a new BlueSteel Editor baking all the shapes from a proxy mesh.

        Parameters:
            proxy_mesh (str): The name of the proxy mesh to use.

        Returns:
            str: The name of the newly created editor mesh.

        Raises:
            ShapeImportCancelled: If the user cancelled the progress bar.
        """
        self.zero_out()
        editor_mesh = cmds.duplicate(proxy_mesh, name=f"{proxy_mesh.split('|')[-1]}_Baked")[0]
        shapes = self.get_all_shapes().sort_for_insertion()
        total_shapes = len(shapes)
        new_editor = None
        processed = 0
        # directories already in the Shape Editor, so a cleanup only removes the
        # ones created by this bake
        existing_directories = set(cmds.getAttr(
            "shapeEditorManager.blendShapeDirectory", multiIndices=True,
        ) or []) if cmds.objExists("shapeEditorManager") else set()
        # --- Start the progress bar ---
        gMainProgressBar = mel.eval('$tmp = $gMainProgressBar')
        cmds.progressBar(gMainProgressBar, edit=True,
                        beginProgress=True,
                        isInterruptable=True,
                        status=f'Baking {total_shapes} shapes...',
                        maxValue=total_shapes)
        try:
            new_editor = self.create_new(proxy_mesh, editor_mesh, self.separator)
            for shape in shapes:
                if cmds.progressBar(gMainProgressBar,
                                    query=True,
                                    isCancelled=True):
                    raise ShapeImportCancelled(
                        f"Baking cancelled after {processed} of {total_shapes} shapes.",
                        processed=processed,
                        total=total_shapes,
                    )
                # we need to advance the progress bar for each shape
                cmds.progressBar(gMainProgressBar,
                                 edit=True,
                                 step=1,
                                 status=f'Baking shape: {shape}...')
                self.set_shape_pose(shape)
                new_editor.commit_shape(shape, proxy_mesh)
                processed += 1
        except Exception:
            # a cancelled or failed bake must not leave a half baked editor behind
            try:
                directory_name = f"{proxy_mesh}_Blendshapes_GRP"
                if cmds.objExists("shapeEditorManager"):
                    directories = cmds.getAttr(
                        "shapeEditorManager.blendShapeDirectory", multiIndices=True,
                    ) or []
                    for index in directories:
                        if index in existing_directories:
                            continue
                        if cmds.getAttr(
                            f"shapeEditorManager.blendShapeDirectory[{index}].directoryName"
                        ) == directory_name:
                            self.remove_shape_editor_directory(index)
                if new_editor is not None and cmds.objExists(new_editor.container.name):
                    # the network container name lives on the main container, so we
                    # need it before the container itself is deleted
                    network_container = new_editor.node_network_container
                    network_container_name = network_container.name if network_container else None
                    # deleting the container also removes its members (blendshapes,
                    # controls, network container, ...)
                    cmds.delete(new_editor.container.name)
                    # safety net in case the network container survived the deletion
                    if network_container_name and cmds.objExists(network_container_name):
                        cmds.delete(network_container_name)
                if cmds.objExists(editor_mesh):
                    cmds.delete(editor_mesh)
            except Exception as cleanup_error:
                cmds.warning(f"Could not clean up the partial editor baked from '{proxy_mesh}': {cleanup_error}")
            raise
        finally:
            # --- End the progress bar ---
            cmds.progressBar(gMainProgressBar, edit=True, endProgress=True)
            # refreshing the viewport to remove the progress bar artifacts
            cmds.refresh(force=True)

        return new_editor.name



    def ingest_shapes_from_blendshape_node(self, blendshape_node: str,
                                           absolute_delta: bool,
                                           control_sorting: dict = None,
                                           custom_shapes_colors: dict = None) -> int:
        """
        Ingest shapes from a blendshape node into the Blue Steel rig.
        Parameters:
            blendshape_node (str): The name of the blendshape node to ingest
            absolute_delta (bool): Whether to treat the blendshape node as an absolute delta
            control_sorting (dict): A dictionary defining the sorting order for controls.
            custom_shapes_colors (dict): A dictionary defining custom colors for shapes.
        Returns:
            int: The number of shapes successfully ingested.
        Raises:
            ShapeImportCancelled: If the user cancelled the progress bar.
        """
        if not blendshape_node or not cmds.objExists(blendshape_node):
            raise ValueError(f"Blendshape node '{blendshape_node}' does not exist.")
        processed = 0
        try:
            # we need to create a commit mesh and link it to the blendshape node.
            commit_mesh = self.duplicate_base_mesh_neutral_state(mesh_name=f"{self.editor_base_name}_commitMesh")
            
            self._connect_mesh_to_blendshape(commit_mesh, blendshape_node)
            
            delta_blendshape = Blendshape(blendshape_node)
            # let's get the weights from the blendshape node and build a network to see if there are invalid shapes.
            network = Network()
            shapes_names = utilities.sort_for_insertion(delta_blendshape.get_weights(), self.separator)
            for weight in shapes_names:
                # we also make sure the weights are all at 0
                delta_blendshape.set_weight_value(weight, 0.0)
                shape = network.create_shape(weight)
                network.add_shape(shape)
            if network.get_invalid_shapes():
                raise ValueError(f"Blendshape node '{blendshape_node}' contains invalid shape names: {network.get_invalid_shapes()}")
            gMainProgressBar = mel.eval('$tmp = $gMainProgressBar')
            total_shapes = len(shapes_names)

            # --- Start the progress bar ---
            cmds.progressBar(gMainProgressBar, edit=True,
                            beginProgress=True,
                            isInterruptable=True,
                            status=f'Processing {total_shapes} shapes...',
                            maxValue=total_shapes)


            for weight in shapes_names:
                if cmds.progressBar(gMainProgressBar,
                                    query=True,
                                    isCancelled=True):
                    raise ShapeImportCancelled(
                        f"Import cancelled after {processed} of {total_shapes} shapes.",
                        processed=processed,
                        total=total_shapes,
                    )
                # we need to advance the progress bar for each shape
                cmds.progressBar(gMainProgressBar,
                                 edit=True,
                                 step=1,
                                 status=f'Committing shape: {weight}...')
                delta_blendshape.set_weight_value(weight, 1.0)
                self.commit_shape(weight, commit_mesh, invert_shape=absolute_delta)
                delta_blendshape.set_weight_value(weight, 0.0)
                processed += 1
            if control_sorting is not None:
                self.write_face_ctrl_sorting_attribute(control_sorting)
            if custom_shapes_colors is not None:
                self.write_custom_shapes_colors(custom_shapes_colors)
            
        finally:
            cmds.progressBar(gMainProgressBar, edit=True, endProgress=True)
            if cmds.objExists(delta_blendshape.name):
                cmds.delete(delta_blendshape.name)
            if cmds.objExists(commit_mesh):
                cmds.delete(commit_mesh)
        return processed
            
        
    def import_blendshape_node(self, import_path: str):
        """
        Import a blendshape node from a mb or ma file into the Blue Steel rig.
        Parameters:
            import_path (str): The path to the mb or ma file to import
        Returns:
            The name of the imported blendshape node
        """
        if not os.path.isfile(import_path):
            raise ValueError(f"Import path '{import_path}' is not a valid file.")
        extension = os.path.splitext(import_path)[1].lower()
        file_types = {".ma": "mayaAscii", ".mb": "mayaBinary"}
        if extension not in file_types:
            raise ValueError("Import path must end with '.ma' or '.mb'.")
        # importing the blendshape node
        imported_nodes = cmds.file(
            import_path,
            i=True,
            type=file_types[extension],
            options="v=0",
            returnNewNodes=True,
            namespace="imported_blendshape",
        )
        # filtering the imported nodes to find the blendshape node
        imported_blendshapes = [node for node in imported_nodes if cmds.nodeType(node) == "blendShape"]
        if not imported_blendshapes:
            raise ValueError(f"No blendshape node found in '{import_path}'.")
        if len(imported_blendshapes) > 1:
            raise ValueError(f"Multiple blendshape nodes found in '{import_path}'. Expected only one.")
        return imported_blendshapes[0]


    @pause_shape_editor
    @disable_viewport_update
    @timed
    def import_shapes_from_blendshape_node(self, import_path: str, absolute_delta: bool = False) -> int:
        """
        Import shapes from a blendshape node in a mb or ma file into the Blue Steel rig.
        Parameters:
            import_path (str): The path to the mb or ma file to import
            absolute_delta (bool): Whether to treat the blendshape node as an absolute delta
        Returns:
            int: The number of shapes successfully imported.
        Raises:
            ShapeImportCancelled: If the user cancelled the progress bar.
        """
        # let's store the current pose
        self._store_current_pose()
        blendshape_node = None
        try:
            blendshape_node = self.import_blendshape_node(import_path)
            meta_data_attr = ENVIRONMENT.SHAPES_SEQUENCE_META_DATA_ATTR_STRING_IDENTIFIER
            sequence_meta_data = {}
            if cmds.attributeQuery(meta_data_attr, node=blendshape_node, exists=True):
                sequence_meta_data = attrUtils.read_json_attr(blendshape_node, meta_data_attr)
            control_sorting = sequence_meta_data.get("controlSorting", None)
            custom_shapes_colors = sequence_meta_data.get("customShapeColorAttributes", None)
            return self.ingest_shapes_from_blendshape_node(blendshape_node=blendshape_node,
                                                           absolute_delta=absolute_delta,
                                                           control_sorting=control_sorting,
                                                           custom_shapes_colors=custom_shapes_colors)
        finally:
            # we can delete the imported blendshape node now
            if blendshape_node and cmds.objExists(blendshape_node):
                cmds.delete(blendshape_node)
            # restore the previous pose
            self.zero_out()
            self._restore_stored_pose()

    @timed
    def export_shapes_as_blendshape_node(self, export_path: str, absolute_delta: bool = False):
        """
        Export the Blue Steel rig's shapes as a blendshape node in a mb or ma file.
        Parameters:
            export_path (str): The path to export the mb or ma file to
            absolute_delta (bool): Whether to export the blendshape node as an absolute delta
        """
        self._store_current_pose()
        if self.blendshape is None:
            raise ValueError("Main blendshape not found.")
        extension = os.path.splitext(export_path)[1].lower()
        file_types = {".ma": "mayaAscii", ".mb": "mayaBinary"}
        # we need to make sure that the folders of the export path exist
        os.makedirs(os.path.dirname(export_path), exist_ok=True)
        if absolute_delta:
            export_blendshape_name = self.create_absolute_delta_blendshape()
            cmds.select(export_blendshape_name, replace=True)
        else:
            export_blendshape_name = cmds.duplicate(self.blendshape.name, name=f"{self.blendshape.name}_export")[0]
            cmds.setAttr(f"{export_blendshape_name}.midLayerParent", 0)
            # this is probably not a member of the container but better be safe.
            if export_blendshape_name in self.container.members:
                self.container.remove_member(export_blendshape_name)
            cmds.select(export_blendshape_name, replace=True)
        shapes_names =cmds.listAttr(f"{export_blendshape_name}.w", m=True) or []
        print(f"Found shapes: {shapes_names}")
        shapes_names = utilities.sort_for_insertion(shapes_names)
        self._add_sequence_metadata_to_node(export_blendshape_name,
                                            absolute_delta,
                                            shapes_names)
        print(f"Exporting blendshape node '{export_blendshape_name}' to '{export_path}'...")
        cmds.file(
            export_path,
            force=True,
            options="v=0",
            type=file_types[extension],
            exportSelected=True,
            )
        cmds.delete(export_blendshape_name)
        self.zero_out()
        self._restore_stored_pose()


    def create_absolute_delta_blendshape(self):
        """
        Create a new blendshape node that contains the absolute delta of the main blendshape.
        Parameters:
        Returns:
            str: The name of the new blendshape node
        """
        # we need to duplicate the base mesh in neutral state.
        neutral_mesh = self.duplicate_base_mesh_neutral_state(mesh_name=f"{self.editor_base_name}_neutralMesh")
        blendshape_name = f"{self.editor_base_name}_absoluteDelta"
        delta_blenshape = cmds.blendShape(neutral_mesh, name=blendshape_name)[0]
        delta_blenshape = Blendshape(delta_blenshape)
        # we need the shape names from the main blendshape
        shapes = self.get_all_shapes()
        # we need to create a progress bar for the shape insertion
        gMainProgressBar = mel.eval('$tmp = $gMainProgressBar')
        total_shapes = len(shapes)
        try:
                # --- Start the progress bar ---
                cmds.progressBar(gMainProgressBar, edit=True,
                                beginProgress=True,
                                isInterruptable=True,
                                status=f'Processing {total_shapes} shapes...',
                                maxValue=total_shapes)
                for i, shape in enumerate(shapes.sort_for_insertion(), start=1):
                    self.set_shape_pose(shape)
                    delta_blenshape.add_target(weight_name=shape, target_object=self.base_mesh, disconnect_target=True)
                    cmds.progressBar(gMainProgressBar, edit=True, step=1, status=f'Processing {i}/{total_shapes} shapes...')
        except Exception as e:
            print("="*60)
            print(f"Error committing shape selected meshes:")
            traceback.print_exc()
            print("="*60)
        # we can disconnect the neutral mesh and get rid of it.
        finally:
            cmds.progressBar(gMainProgressBar, edit=True, endProgress=True)
            cmds.disconnectAttr(f"{delta_blenshape.name}.outputGeometry[0]", f"{neutral_mesh}.inMesh")
            cmds.delete(neutral_mesh)
        return delta_blenshape.name

    def _add_sequence_metadata_to_node(self, node_name: str,
                                       absolute_delta: bool,
                                       shape_names: list,):
        """Add sequence metadata to the specified node.

        Args:
            node_name (str): The name of the node to add metadata to.
            absolute_delta (bool): Whether the export is using absolute delta.
            shape_names (list): A list of shape names to include in the metadata.
        """
        metadata_attr = ENVIRONMENT.SHAPES_SEQUENCE_META_DATA_ATTR_STRING_IDENTIFIER
        sequence_meta_data = {}
        current_unit_time = cmds.currentTime(query=True)
        sequence_meta_data["totalShapes"] = len(shape_names)
        sequence_meta_data["shapesList"] = shape_names
        sequence_meta_data["controlSorting"] = self.read_face_ctrl_sorting_attribute() or []
        sequence_meta_data["customShapeColorAttributes"] = self.read_custom_shapes_colors() or {}
        sequence_meta_data["currentUnitTime"] = current_unit_time
        sequence_meta_data["exportType"] = "absolute" if  absolute_delta else "relative"
        sequence_meta_data["editorVersion"] = str(ENVIRONMENT.VERSION)
        if not cmds.attributeQuery(metadata_attr, node=node_name, exists=True):
                cmds.addAttr(node_name, longName=metadata_attr, dataType="string")
        sequence_meta_data_json = json.dumps(sequence_meta_data)
        cmds.setAttr(f"{node_name}.{metadata_attr}", sequence_meta_data_json, type="string")

    @disable_viewport_update
    @timed
    def export_shapes_as_alembic(self,
                                 export_path: str,
                                 absolute_delta: bool = False):
        """
        Export the Blue Steel rig's blendshape node as an Alembic file.
        Parameters:
            export_path (str): The path to export the Alembic file to
            absolute_delta (bool): Whether to export the Alembic file with absolute delta (default: False)
        Returns:
            None
        """
        # making sure the alembic plugin is loaded
        if not cmds.pluginInfo("AbcExport", query=True, loaded=True):
            cmds.loadPlugin("AbcExport")
        try:
            metadata_attr = ENVIRONMENT.SHAPES_SEQUENCE_META_DATA_ATTR_STRING_IDENTIFIER
            if self.blendshape is None or not cmds.objExists(self.blendshape.name):
                raise ValueError("No blendshape node found in the current editor.")
            blendshape_name = self.blendshape.name

            extension = os.path.splitext(export_path)[1].lower()
            file_types = {".abc": "Alembic"}
            if extension not in file_types:
                raise ValueError("Export path must end with '.abc'.")
            root_neutral = self.duplicate_base_mesh_neutral_state("root_neutral")
            # we need to create a bogus blendshape
            if absolute_delta:
                export_blendshape_name = self.create_absolute_delta_blendshape()
            else:
                export_blendshape_name = cmds.duplicate(blendshape_name)[0]
            # we need to connect the blendshape to the root neutral mesh
            self._connect_mesh_to_blendshape(root_neutral, export_blendshape_name)
            # now we need to get the shapes on the timeline to export the meshcache
            weights = cmds.listAttr(f"{export_blendshape_name}.weight", multi=True)
            shape_names = utilities.sort_for_insertion(weights, self.separator)
            for shape_name in shape_names:
                cmds.setAttr(f"{export_blendshape_name}.{shape_name}", 0)
            frames_range = range(0, len(shape_names)+1)
            cmds.setKeyframe(export_blendshape_name, attribute=shape_names, t=frames_range)
            # now we need to set the blendshape weights according to the timeline
            for frame, shape_name in zip(frames_range[:-1], shape_names):
                cmds.setKeyframe(export_blendshape_name, attribute=shape_name, t=[frame], v=1.0)

            self._add_sequence_metadata_to_node(root_neutral, absolute_delta, shape_names)

            # creating the job string
            # AbcExport tokenizes its job string on spaces, so the file path must be
            # wrapped in double quotes to survive paths that contain spaces. Its parser
            # also treats backslashes as escape characters (even inside quotes), so we
            # normalize to forward slashes as well.
            job_string = "-frameRange {0} -attr {1} -dataFormat ogawa -root {2} -file \"{3}\""
            frame_range = f"0 {len(shape_names)}"
            export_path = export_path.replace("\\", "/")
            job_string = job_string.format(frame_range, metadata_attr, root_neutral, export_path)
            result = cmds.AbcExport(j=job_string)
            print(f"{len(shape_names)} shapes successfully exported to {export_path}")     
        except Exception as e:
            print(f"Error occurred during export: {e}")
        finally:
            cmds.delete(root_neutral)

    
    @disable_viewport_update
    @timed
    def import_shapes_from_alembic(self, import_path: str, absolute_delta: bool = False):
        """
        Import shapes from an Alembic file.
        Parameters:
            import_path (str): The path to the Alembic file to import
            absolute_delta (bool): Whether to import as absolute delta shapes
        Returns:
            None
        """
        # making sure the alembic plugin is loaded
        if not cmds.pluginInfo("AbcImport", query=True, loaded=True):
            cmds.loadPlugin("AbcImport")
        try:
            # setting up the progress bar for the import process
            gMainProgressBar = mel.eval('$tmp = $gMainProgressBar')
            processed = 0
            current_frame = cmds.currentTime(query=True)
            current_unit_time = cmds.currentUnit(query=True, time=True)
            if not os.path.exists(import_path):
                raise FileNotFoundError(f"Alembic file not found: {import_path}")

            import_group = cmds.createNode("transform", name="imported_shapes_cache")
            imported_node = cmds.AbcImport(import_path, mode="import", rpr = import_group)
            import_group_children = cmds.listRelatives(import_group, children=True, type="transform") or []
            if len(import_group_children) == 1:
                imported_root = import_group_children[0]
            else:
                raise RuntimeError(f"Expected exactly one imported root node, but found {len(import_group_children)}")
            meta_data_attr = ENVIRONMENT.SHAPES_SEQUENCE_META_DATA_ATTR_STRING_IDENTIFIER
            if not cmds.attributeQuery(meta_data_attr, node=imported_root, exists=True):
                raise RuntimeError(f"Expected meta data attribute '{meta_data_attr}' not found on imported root node '{imported_root}'")
            sequence_meta_data = attrUtils.read_json_attr(imported_root, meta_data_attr)
            total_shapes = sequence_meta_data.get("totalShapes", None)
            if total_shapes is None:
                raise RuntimeError(f"Total shapes information not found in the meta data of imported root node '{imported_root}'")
            shapes_list = sequence_meta_data.get("shapesList", None)
            if shapes_list is None:
                raise RuntimeError(f"Shapes list information not found in the meta data of imported root node '{imported_root}'")
            import_unit_time = sequence_meta_data.get("currentUnitTime", None)
            if import_unit_time is None:
                raise RuntimeError(f"Current unit time information not found in the meta data of imported root node '{imported_root}'")
            control_sorting = sequence_meta_data.get("controlSorting", None)
            if control_sorting is not None:
                self.write_face_ctrl_sorting_attribute(control_sorting)
            custom_shape_color_attributes = sequence_meta_data.get("customShapeColorAttributes", None)
            if custom_shape_color_attributes is not None:
                self.write_custom_shapes_colors(custom_shape_color_attributes)
            if import_unit_time != current_unit_time:
                cmds.currentUnit(time=import_unit_time)
            # now we need to create the mesh for the ingestion. We will duplicate the mesh at the last frame of the sequence
            cmds.currentTime(total_shapes)
            ingestion_neutral_mesh = cmds.duplicate(imported_root, name=f"{imported_root}_ingestion", fullPath=True)[0]
            editor_neutral_mesh = self.duplicate_base_mesh_neutral_state(f"{imported_root}_editor_neutral")
            chache_blend_shape = cmds.blendShape([editor_neutral_mesh, imported_root],
                                                ingestion_neutral_mesh,
                                                name=f"{imported_root}_cache_blendShape",
                                                weight=[(0, 1.0), (1, 1.0)] )[0]
            
            # --- Start the progress bar ---
            cmds.progressBar(gMainProgressBar, edit=True,
                            beginProgress=True,
                            isInterruptable=True,
                            status=f'Processing {total_shapes} shapes...',
                            maxValue=total_shapes)
            cmds.currentTime(0)
            for i, shape_name in enumerate(shapes_list):
                if cmds.progressBar(gMainProgressBar,
                                    query=True,
                                    isCancelled=True):
                    raise ShapeImportCancelled(
                        f"Import cancelled after {processed} of {total_shapes} shapes.",
                        processed=processed,
                        total=total_shapes,
                    )
                # we need to advance the progress bar for each shape
                cmds.progressBar(gMainProgressBar,
                                 edit=True,
                                 step=1,
                                 status=f'Committing shape: {shape_name}...')
                cmds.setAttr(f"{imported_node}.offset", -i)
                self.commit_shape(shape_name, ingestion_neutral_mesh, invert_shape=absolute_delta)
                processed += 1
                cmds.progressBar(gMainProgressBar, edit=True, progress=processed)
        finally:
            cmds.delete(imported_node)
            cmds.delete(chache_blend_shape)
            cmds.delete(editor_neutral_mesh)
            cmds.delete(ingestion_neutral_mesh)
            cmds.delete(imported_root)
            cmds.delete(import_group)
            cmds.currentUnit(time=current_unit_time)
            cmds.currentTime(current_frame)
            cmds.progressBar(gMainProgressBar, edit=True, endProgress=True)
        


    @undoable
    def export_all_objs(self, export_directory: str, custom_mesh_name: str = None):
        """
        Export all shapes from the Blue Steel rig to OBJ files.
        Parameters:
            export_directory (str): The directory to export the OBJ files to
        Returns:
            list: A list of file paths to the exported OBJ files
        """
        shape_names = [str(shape) for shape in self.network._shapes]
        return self.export_objs(shape_names, export_directory, custom_mesh_name)
    
    def export_objs(self, shape_names: list, export_directory: str, custom_mesh_name: str = None):
        """
        Export shapes from the Blue Steel rig to OBJ files.
        Parameters:
            shape_names (list): A list of shape names to export
            export_directory (str): The directory to export the OBJ files to
        Returns:
            list: A list of file paths to the exported OBJ files
        """
        exported_files = []
        base_mesh = self.base_mesh
        if custom_mesh_name is not None and cmds.objExists(custom_mesh_name):
            base_mesh = custom_mesh_name
        # exporting the neutral shape
        # check if there is a mesh named "neutral" in the scene already
        old_neutral = None
        if cmds.objExists("neutral"):
            old_neutral = cmds.rename("neutral", "neutral_temp_bsExport")
        neutral = cmds.duplicate(base_mesh, name="neutral")[0]
        neutral_export_path = os.path.join(export_directory, "neutral.obj")

        base_points = self.blendshape.get_base_points()
        mayaUtils.set_mesh_raw_points(neutral, base_points)
        

        cmds.select(neutral, replace=True)
        cmds.file(neutral_export_path,
                    force=True,
                    options="groups=0;ptgroups=0;materials=0;smoothing=1;normals=1",
                    type="OBJexport", exportSelected=True)
        cmds.delete(neutral)
        if old_neutral is not None:
            cmds.rename(old_neutral, "neutral")
        # Get the main progress bar control name
        gMainProgressBar = mel.eval('$tmp = $gMainProgressBar')
        total_shapes = len(shape_names)
        # --- Start the progress bar ---
        cmds.progressBar(gMainProgressBar, edit=True,
                        beginProgress=True,
                        isInterruptable=True,
                        status=f'Processing {total_shapes} shapes...',
                        maxValue=total_shapes)
        try:
            for shape_name in shape_names:
                cmds.progressBar(gMainProgressBar, edit=True,
                                step=1,
                                status=f'Exporting shape: {shape_name}...')
                shape = self.network.get_shape(shape_name)
                if shape is None:
                    print(f"Warning: Shape '{shape_name}' not found in the network. Skipping export.")
                    continue
                self.set_shape_pose(shape)
                # duplicate the base mesh and rename it to the shape name
                renamed_temp = None
                if cmds.objExists(shape_name):
                    renamed_temp = cmds.rename(shape_name, f"{shape_name}_temp_bsExport")
                duplicated_mesh = cmds.duplicate(base_mesh, name=shape_name)[0]

                export_path = os.path.join(export_directory, f"{shape_name}.obj")
                cmds.select(duplicated_mesh, replace=True)
                cmds.file(export_path,
                        force=True,
                        options="groups=0;ptgroups=0;materials=0;smoothing=0;normals=1",
                        type="OBJexport", exportSelected=True)
                cmds.delete(duplicated_mesh)
                if renamed_temp is not None:
                    cmds.rename(renamed_temp, shape_name)
                exported_files.append(export_path)
        except Exception as e:
            print(f"An error occurred during export: {e}")
        # --- End the progress bar ---
        finally:
            cmds.progressBar(gMainProgressBar, edit=True, endProgress=True)
            # refreshing the viewport to remove the progress bar artifacts
            cmds.refresh(force=True)
        return exported_files

    #############################################################################################
    # Shapes management
    #############################################################################################
    def get_related_shapes_downstream(self, shape: Shape):
        """
        Get all the descendants of a shape in the Blue Steel rig.
        Parameters:
            shape (Shape): The shape to get the descendants for
        Returns:
            list: A list of Shape instances that are descendants of the given shape.    
        """
        descendants = self.network._shapes.get_related_shapes_downstream(shape)
        return descendants

    def get_related_shapes_upstream(self, shape: Shape):
        """
        Get all the ancestors of a shape in the Blue Steel rig.
        Parameters:
            shape (Shape): The shape to get the ancestors for
        Returns:
            list: A list of Shape instances that are ancestors of the given shape.
        """
        ancestors = self.network._shapes.get_related_shapes_upstream(shape)
        return ancestors

    def get_primary_shapes(self):
        """
        Get the primary shapes from the blendshape.
        Returns:
            list: A list of primary Shape instances.
        """
        self.sync_network() # just rebuilding the network to make sure it's up to date
        primary_shapes = self.network.get_primary_shapes()
        return primary_shapes

    def get_primary_weights(self):
        """
        Get the primary weights from the blendshape.
        Returns:
            list: A list of primary weight names.
        """
        self.sync_network() # just rebuilding the network to make sure it's up to date
        primary_shapes = self.network.get_primary_shapes()
        weights = self.blendshape.get_weights()
        primary_weights = [w for w in weights if w in primary_shapes]
        return primary_weights

    def get_all_shapes(self):
        """
        Get all the shapes from the blendshape.
        Returns:
            list: A list of all Shape instances.
        """
        self.sync_network() # just rebuilding the network to make sure it's up to date
        return self.network._shapes

    def get_related_shapes(self, shape_names: list):
        """
        Get all the related shapes (parents and children) of the given shapes.
        Parameters:
            shape_names (list): A list of shape names to get the related shapes for
        Returns:
            ShapeList: A list of Shape instances that are related to the given shapes.
        """
        self.sync_network() # just rebuilding the network to make sure it's up to date
        return self.network.get_related_shapes(shape_names)

    def get_work_blendshape_weights(self):
        """
        Get all the work shape names from the work blendshape.
        Returns:
            list: A list of work shape names.
        """
        if self.work_blendshape is None:
            raise ValueError("Work blendshape not found.")
        work_weights = self.work_blendshape.get_weights()
        return work_weights

    def get_primaries_target_dirs(self):
        """
        It will traverse the PrimaryShapes and build the hierarchy of the target directories for the primary shapes.
        Returns:
            dict: A dictionary where the keys are the primary shape names and the values are lists of target directory names that are parents of the primary shape weight.
        """
        start_time = time.time()
        primary_shapes = self.network.get_primary_shapes()
        primaries_target_dirs = {}
        if not primary_shapes:
            if TIMED:
                print(f"get_primaries_target_dirs took {time.time() - start_time} seconds")
            return primaries_target_dirs

        # Build weight lookup once instead of calling get_weight_by_name per primary.
        weights = self.blendshape.get_weights() or set()
        weight_by_name = {str(weight): weight for weight in weights}

        blendshape_name = self.blendshape.name

        # Build weight -> parent directory index map once.
        parent_dir_indices = cmds.getAttr(f"{blendshape_name}.parentDirectory", mi=True) or []
        weight_parent_dir = {
            weight_id: cmds.getAttr(f"{blendshape_name}.parentDirectory[{weight_id}]")
            for weight_id in parent_dir_indices
        }

        # Cache all target directory names and parent links once.
        target_dir_indices = cmds.getAttr(f"{blendshape_name}.targetDirectory", mi=True) or []
        target_dir_name = {}
        target_dir_parent = {}
        for dir_index in target_dir_indices:
            target_dir_name[dir_index] = cmds.getAttr(
                f"{blendshape_name}.targetDirectory[{dir_index}].directoryName"
            )
            target_dir_parent[dir_index] = cmds.getAttr(
                f"{blendshape_name}.targetDirectory[{dir_index}].parentIndex"
            )

        for primary in primary_shapes:
            weight = weight_by_name.get(str(primary))
            if weight is None:
                continue

            parent_dirs = []
            current_dir_index = weight_parent_dir.get(weight.id)
            while current_dir_index not in (None, 0):
                current_dir_name = target_dir_name.get(current_dir_index)
                if current_dir_name is None or current_dir_name == ENVIRONMENT.PRIMARY_SHAPES_GRP_NAME:
                    break
                parent_dirs.append(current_dir_name)
                current_dir_index = target_dir_parent.get(current_dir_index)

            primaries_target_dirs[primary] = parent_dirs
        end_time = time.time()
        if TIMED:
            print(f"get_primaries_target_dirs took {end_time - start_time} seconds")
        return primaries_target_dirs
    
    def get_active_primary_weights(self):
        """
        Get all the active primary weights from the blendshape.
        Returns:
            list: A list of active primary weight names.
        """
        primary_shapes = self.network.get_primary_shapes()
        # print("Primary shapes:", primary_shapes)
        active_weights = []
        for w in self.blendshape.get_weights():
            value = self.blendshape.get_weight_value(w)
            if value != 0 and w in primary_shapes:
                # print(f"Active weight: {w} with value {value}")
                active_weights.append(w)

        # active_weights = [w for w in self.blendshape.get_weights() if self.blendshape.get_weight_value(w) != 0 and w in primary_shapes]
        return active_weights

    def get_active_state_name(self):
        """
        Generate the name based on all the weights on self.blendshape that are not zero.
        Returns:
            str: The generated name for the active state.
        """
        active_weights = self.get_active_primary_weights()
        if not active_weights:
            return None
        weight_names = list()
        for w in active_weights:
            weight_value = self.blendshape.get_weight_value(w)
            if weight_value < 0:
                raise ValueError(f"Weight {w} has a negative value {weight_value}. "
                                 "Active state name cannot be generated with negative weights.")
            if weight_value > 1:
                raise ValueError(f"Weight {w} has a value greater than 1 ({weight_value}). "
                                 "Active state name cannot be generated with weights greater than 1.")
            weight_str_value = int(round(weight_value * 100)) if weight_value < 1 else ""
            weight_names.append(f"{w}{weight_str_value}")

        return self.separator.join(sorted(weight_names))

    def get_shape(self, shape_name: str):
        """
        Get a shape from the Blue Steel network.
        Parameters:
            shape_name (str): The name of the shape to get
        Returns:
            Shape: The shape instance if found, None otherwise.
        Example:
            >>> shape = blue_steel.get_shape("myShape")
            >>> print(shape)
            Shape: myShape
        """
        return self.network.get_shape(shape_name)

    def add_primary_shape(self, mesh: str, shape: Shape, invert_shape: bool = True):
        """
        Add a primary shape to the Blue Steel rig.
        Parameters:
            mesh (str): The name of the mesh to add the shape to
            shape (Shape): The shape instance to add
            invert_shape (bool): Whether to invert the shape
        Returns:
            Either if the shape was ADDED or UPDATED.
        """
        return_value = None
        # setting the pose of the rig to the primary shape
        if mesh is None or not cmds.objExists(mesh):
            mesh = self.base_mesh
            #raise ValueError(f"Shape {shape} does not exist")
        
        # check if the shape already exists in the blendshape
        if shape not in self.blendshape.get_weights(): # this is a new primary shape
            # we need to add the primary weight to the control group
            ctrl_attr = attrUtils.add_float_attr(self.face_ctrl, shape)
            if ctrl_attr is None:
                raise ValueError(f"Failed to add control attribute for shape '{shape}'.")
            try:
                w = self.blendshape.add_target(weight_name=shape)   
            except Exception as e:
                attrUtils.remove_attribute(self.face_ctrl, shape)
                raise ValueError(f"Failed to add primary shape '{shape}': {e}")
            # we need to connect the the blendshape weight to the face control attribute
            cmds.connectAttr(ctrl_attr,f"{self.blendshape.name}.{shape}", force=True)
            self.container.bind_attribute(ctrl_attr)
            self.face_ctrl_needs_reordering = True
            if VERBOSE:
                print(f"Adding new {shape.type} shape {shape}")
            return_value = "ADDED"
            # let's create a shape target directory under the primary shapes group
            primary_dir = self.blendshape.get_target_dirs_by_name(ENVIRONMENT.PRIMARY_SHAPES_GRP_NAME)
            if primary_dir == []: # we need to create the primary shapes group
                primary_dir = self.blendshape.add_target_dir(ENVIRONMENT.PRIMARY_SHAPES_GRP_NAME)
            else:
                primary_dir = primary_dir[0]
            primary_shape_dir = self.blendshape.add_target_dir(name=shape,
                                                               parent_index=primary_dir.index)
            # let's parent the weight to the primary shape dir
            self.blendshape.set_weight_parent_directory(w, primary_shape_dir)
            # will add a split attribute to the shape to store the split maps
            self.add_primary_split_map_attribute(shape)
            self.set_shape_pose(shape)
        else:
            w = self.blendshape.get_weight_by_name(shape)
                    # we need to reset the delta of the shape before extracting the combo shape
            self.blendshape.reset_target(weight=w)
            self.set_shape_pose(shape)
            if VERBOSE:
                print(f"Updating existing {shape.type} shape {shape}")
            return_value = "UPDATED"
        if invert_shape:
            # extracting the combo shape
            inverted_shape = cmds.invertShape(self.base_mesh, mesh)
            self.blendshape.connect_mesh_to_target(w.id, inverted_shape)
            cmds.delete(inverted_shape)
        else:
            self.blendshape.connect_mesh_to_target(w.id, mesh)
            self.blendshape.disconnect_mesh_from_target(w.id)
        shape.weight_id = w.id
        self.network.add_shape(shape)
        # we will set the shape now
        if return_value == "ADDED":
            self._add_primary_to_face_ctrl_sorting(str(shape))
        
        return return_value

    @undoable
    def duplicate_base_mesh_neutral_state(self, mesh_name: str)->str:
        """
        Duplicate the base mesh in its neutral state.
        Parameters:
            mesh_name (str): The name of the duplicated mesh.
        Returns:
            str: The name of the duplicated mesh.
        """
        base_mesh = self.base_mesh
        if base_mesh is None:
            raise ValueError("Base mesh not found.")
        duplicated = cmds.duplicate(base_mesh, name=mesh_name, fullPath = True)[0]
        # we need to unlock all the transform attributes of the duplicated mesh
        for axis in ["X", "Y", "Z"]:
            for attr in ["translate", "rotate", "scale"]:
                cmds.setAttr(f"{duplicated}.{attr}{axis}", lock=False)
        # we need to remove all the intermediate objects.
        shapes = cmds.listRelatives(duplicated, shapes=True, fullPath=True) or []
        for shape in shapes:
            if cmds.getAttr(f"{shape}.intermediateObject"):
                cmds.delete(shape)
        # we need to get the base mesh points and set them to the duplicated mesh to make sure it's in the neutral state without any deformations
        base_points = self.blendshape.get_base_points()
        mayaUtils.set_points_from_numpy(duplicated, base_points)
        return duplicated


    def duplicate_base_mesh_at_current_pose(self)->str: 
        """
        Duplicate the base mesh at the current pose.
        Returns:
            str: The name of the duplicated mesh.
        """
        pose_name = self.get_active_state_name()
        if pose_name is None:
            raise ValueError("Cannot duplicate base mesh at current pose because no primary shapes are active.")
        base_mesh = self.base_mesh
        if base_mesh is None:
            raise ValueError("Base mesh not found.")
        extracted = cmds.duplicate(base_mesh, name=pose_name, fullPath=True)[0]
        # we need to unlock all the transform attributes of the duplicated mesh
        for axis in ["X", "Y", "Z"]:
            for attr in ["translate", "rotate", "scale"]:
                cmds.setAttr(f"{extracted}.{attr}{axis}", lock=False)
        extract_group = extracted
        if extracted != pose_name:
            extract_group = cmds.createNode("transform", name=f"{pose_name}_extracted_GRP")
            extracted = cmds.parent(extracted, extract_group)[0]
            extracted = cmds.rename(extracted, pose_name)
        # we need to move the mesh to the side
        bbox = mayaUtils.get_mesh_bounding_box(base_mesh)
        offset = (bbox[1][0] - bbox[0][0]) * 1.1
        cmds.move(offset, 0, 0, extract_group, relative=True, worldSpace=True)
        return extracted

    @undoable
    def _add_linked_work_shapes(self, shape_names: list[str], reset_delta: bool = False) -> None:
        """
        Add a linked work shape for an existing shape.
        Parameters:
            shape_names (list[str]): The names of the shapes to link.
        Returns:
            None
        """
        for shape_name in shape_names:
            weight = self.blendshape.get_weight_by_name(shape_name)
            delta = self.blendshape.get_target_delta(weight.id)
            work_shape = self.add_work_shape(shape_name)
            self.work_blendshape.set_target_delta(work_shape.id, delta)
            self.connect_work_blendshape_weight_to_blendshape_weight(work_shape, weight)
        if reset_delta:
            self.reset_delta_for_shapes(shape_names)

    def add_linked_work_shapes(self, shape_names: list[str]) -> None:
        """
        Add linked work shapes without resetting the original shape deltas.
        Parameters:
            shape_names (list[str]): The names of the shapes to link.
        Returns:
            None
        """
        self._add_linked_work_shapes(shape_names, reset_delta=False)

    def convert_shapes_to_work_shapes(self, shape_names: list[str]) -> None:
        """
        Convert a shape into a work shape.
        Parameters:
            shape_names (list[str]): The names of the shapes to convert.
        Returns:
            None
        """
        self._add_linked_work_shapes(shape_names, reset_delta=True)

    def convert_work_shapes_to_new_format(self):
        """
        Convert existing work shapes to the new direcory structure adding the 
        multi-directory for each work shape.
        """
        if self.work_blendshape is None:
            raise ValueError("Work blendshape not found.")
        for weight in self.work_blendshape.get_weights():
            parent_dir = self.work_blendshape.get_weight_parent_directory(weight)
            parent_directories = [parent_dir]
            while True:
                if parent_dir is None:
                    break
                parent_dir = self.work_blendshape.get_target_dir_parent(parent_dir)
                if parent_dir.index == 0:
                    break
                parent_directories.append(parent_dir)
            if len(parent_directories) == 2:
                continue
            elif len(parent_directories) == 1 and parent_directories[0] == weight:
                multi_dir = self.work_blendshape.add_target_dir(f"{weight}_multi")
                self.work_blendshape.set_target_dir_parent(multi_dir, parent_directories[0])
                self.work_blendshape.set_weight_parent_directory(weight, multi_dir)
            elif len(parent_directories) > 2:
                for dir in parent_directories:
                    self.work_blendshape.remove_target_dir(dir)
                mute_dir = self.work_blendshape.get_target_dir_parent(parent_directories[0])
                multi_dir = self.work_blendshape.add_target_dir(f"{weight}_multi")
                self.work_blendshape.set_target_dir_parent(multi_dir, mute_dir)
                self.work_blendshape.set_weight_parent_directory(weight, multi_dir)

    def get_work_shape_multiply_factor(self, shape_name: str) -> float:
        """
        Get the multiply factor for a shape in the work blendshape.
        Parameters:
            shape_name (str): The name of the shape
        Returns:
            float: The multiply factor
        """
        w = self.work_blendshape.get_weight_by_name(shape_name)
        parent_dir = self.work_blendshape.get_weight_parent_directory(w)
        multi_dir = parent_dir
        return self.work_blendshape.get_target_dir_weight_value(multi_dir)


    def set_work_shape_multiply_factor(self, shape_name: str, factor: float):
        """
        Set the multiply factor for a shape in the work blendshape.
        Parameters:
            shape_name (str): The name of the shape
            factor (float): The multiply factor
        Returns:
            None
        """
        w = self.work_blendshape.get_weight_by_name(shape_name)
        if w is None:
            raise ValueError(f"Work shape '{shape_name}' not found in work blendshape.")
        # The multiply factor lives on the weight's immediate parent directory
        # (the ``<name>_multi`` directory), which is the directory
        # ``get_work_shape_multiply_factor`` reads.
        multi_dir = self.work_blendshape.get_weight_parent_directory(w)
        self.work_blendshape.set_target_dir_weight_value(multi_dir, factor)

    def set_work_shape_mute_state(self, shape_name: str, state: bool):
        """
        Mute or unmute a shape in the work blendshape.
        Parameters:
            shape_name (str): The name of the shape to mute or unmute
            state (bool): True to mute, False to unmute
        Returns:
            None
        """
        if self.work_blendshape is None:
            raise ValueError("Work blendshape not found.")
        w = self.work_blendshape.get_weight_by_name(shape_name)
        if w is None:
            raise ValueError(f"Shape {shape_name} does not exist in the work blendshape")
        parent_dir = self.work_blendshape.get_weight_parent_directory(w)
        mute_dir = parent_dir
        while True:
            parent_dir = self.work_blendshape.get_target_dir_parent(mute_dir)
            if parent_dir is None or parent_dir.index == 0:
                break
            mute_dir = parent_dir
        self.work_blendshape.set_target_dir_weight_value(mute_dir, 0.0 if state else 1.0)
        # self.work_blendshape.set_target_mute_state(w, state)

    def sync_up_muted_shapes(self):
        """
        Sync up the muted shapes in the blendshape with the network.
        This is useful when the mute state of the shapes is changed outside of the API.
        Returns:
            None
        """
        self.sync_network() # just rebuilding the network to make sure it's up to date
        muted_shapes = self.get_muted_shapes()
        for shape in self.network._shapes:
            shape.muted = True if shape in muted_shapes else False

    def set_shape_mute_state(self, shape_name: str, state: bool):
        """
        Mute or unmute a shape in the blendshape.
        Parameters:
            shape_name (str): The name of the shape to mute or unmute
            state (bool): True to mute, False to unmute
        Returns:
            None
        """
        self.sync_network() # just rebuilding the network to make sure it's up to date
        w = self.blendshape.get_weight_by_name(shape_name)
        if w is None:
            raise ValueError(f"Shape {shape_name} does not exist in the blendshape")
        # we need to mute the group above the shape only.
        parent_dir = self.blendshape.get_weight_parent_directory(w)
        self.blendshape.set_target_dir_weight_value(parent_dir, 0.0 if state else 1.0)
        shape = self.network.get_shape(shape_name)
        if state:
            self.network.muted_shapes.add(shape)
        else:
            self.network.muted_shapes.discard(shape)

    def unmute_all_shapes(self):
        """
        Unmute all the shapes in the blendshape.
        Returns:
            None
        """
        self.sync_network() # just rebuilding the network to make sure it's up to date
        for w in self.blendshape.get_weights():
            self.blendshape.set_target_mute_state(w, False)
            parent_dir = self.blendshape.get_weight_parent_directory(w)
            self.blendshape.set_target_dir_weight_value(parent_dir, 1.0)
        for shape in self.network._shapes:
            shape.muted = False

    def get_muted_shapes(self):
        """
        Get all the muted shapes from the blendshape.
        Returns:
            list: A list of muted Shape instances.
        """
        self.sync_network() # just rebuilding the network to make sure it's up to date
        muted_shapes = ShapeList([], self.separator)
        weights = self.blendshape.get_weights()
        for w in weights:
            parent_dir = self.blendshape.get_weight_parent_directory(w)
            target_muted = not bool(self.blendshape.get_target_dir_weight_value(parent_dir))
            if target_muted:
                shape = self.network.get_shape(w)
                if shape:
                    muted_shapes.append(shape)
        return muted_shapes
    
    @undoable
    def reset_delta_for_shapes(self, shape_names: list):
        """
        Reset the delta for multiple shapes in the blendshape.
        Parameters:
            shape_names (list): The names of the shapes to reset the delta for
        Returns:
            None
        """
        self.sync_network() # just rebuilding the network to make sure it's up to date
        for shape_name in shape_names:
            w = self.blendshape.get_weight_by_name(shape_name)
            if w is None:
                raise ValueError(f"Shape {shape_name} does not exist in the blendshape")
            self.blendshape.reset_target(weight=w, use_api=False)  


    def add_inbetween_shape(self, mesh: str, shape: Shape, invert_shape: bool = True):
        """
        Add an inbetween shape to the Blue Steel rig.
        Parameters:
            mesh (str): The name of the mesh to add the shape to
            shape (Shape): The shape to add
            invert_shape (bool): Whether to invert the shape
        Returns:
            str: Either "ADDED" if the shape was added or "UPDATED" if the shape was updated.
        """
        if mesh is None or not cmds.objExists(mesh):
            mesh = self.base_mesh
            #raise ValueError(f"Shape {mesh} does not exist")
        # to avoid interference when extracting the delta from the mesh
        return_value = None
        if shape not in self.blendshape.get_weights(): # this is a new inbetween shape
            # setting the pose of the rig to the inbetween shape
            w = self.blendshape.add_target(shape)
            shape.weight_id = w.id
            self.network.add_shape(shape)
            # reset the delta of the shape before setting it
            self.blendshape.reset_target(weight=w)
            if VERBOSE:
                print(f"Adding new {shape.type} shape {shape}")
            return_value = "ADDED"
            # we need to create the remapValue node for the inbetween shape
            self.create_remap_value_node(shape)
            self.update_remap_nodes_values(shape.primaries[0])
            # let's create a shape target directory under the inbetween shapes group
            inbetween_dir = self.blendshape.get_target_dirs_by_name(ENVIRONMENT.INBETWEEN_SHAPES_GRP_NAME)
            if inbetween_dir == []: # we need to create the inbetween shapes group
                inbetween_dir = self.blendshape.add_target_dir(ENVIRONMENT.INBETWEEN_SHAPES_GRP_NAME)
            else:
                inbetween_dir = inbetween_dir[0]
            inbetween_shape_dir = self.blendshape.add_target_dir(name=shape,
                                                                 parent_index=inbetween_dir.index)
            # let's parent the weight to the inbetween shape dir
            self.blendshape.set_weight_parent_directory(w, inbetween_shape_dir)
        else:
            # we need to mute the shape before getting the delta from the mesh
            w = self.blendshape.get_weight_by_name(shape)
            if VERBOSE:
                print(f"Updating existing {shape.type} shape {shape}")
            return_value = "UPDATED"
            shape.weight_id = w.id
            self.network.add_shape(shape)
        # erasing the delta
        self.blendshape.reset_target(weight=w)
        # setting the pose of the rig to the inbetween shape
        self.set_shape_pose(shape)
        # extracting the inbetween shape
        if invert_shape:
            inverted_shape = cmds.invertShape(self.base_mesh, mesh)
            self.blendshape.connect_mesh_to_target(w.id, inverted_shape)
            cmds.delete(inverted_shape)
        else:
            self.blendshape.connect_mesh_to_target(w.id, mesh)
            self.blendshape.disconnect_mesh_from_target(w.id)
        return return_value

    def add_combo_shape(self, mesh: str, shape: Shape, invert_shape: bool = True):
        """
        Add a combo shape to the Blue Steel rig.
        Parameters:
            shape (Shape): The shape to add
        Returns:
            Either if the shape was ADDED or UPDATED.
        """
        return_value = None
        # setting the pose of the rig to the combo shape
        self.set_shape_pose(shape)
        if not cmds.objExists(mesh):
            mesh = self.blendshape.get_base()
            #raise ValueError(f"Shape {mesh} does not exist")
        # check if the shape already exists in the blendshape
        if shape not in self.blendshape.get_weights(): # this is a new combo shape
            if VERBOSE:
                print(f"Adding new {shape.type} shape {shape}")
            return_value = "ADDED"
            w = self.blendshape.add_target(shape)
            # we need to create a target directory under the combo shapes group
            combo_dir = self.blendshape.get_target_dirs_by_name(ENVIRONMENT.COMBO_SHAPES_GRP_NAME)
            if combo_dir == []: # we need to create the combo shapes group
                combo_dir = self.blendshape.add_target_dir(ENVIRONMENT.COMBO_SHAPES_GRP_NAME)
            else:
                combo_dir = combo_dir[0]
            combo_shape_dir = self.blendshape.add_target_dir(name=shape,
                                                             parent_index=combo_dir.index)
            # let's parent the weight to the combo shape dir
            self.blendshape.set_weight_parent_directory(w, combo_shape_dir)

            # we need to create a combo node for the combo shape
            self.create_combo_node(shape)
            
        else:
            w = self.blendshape.get_weight_by_name(shape)
            if VERBOSE:
                print(f"Updating existing {shape.type} shape {shape}")
            return_value = "UPDATED"
        shape.weight_id = w.id
        self.network.add_shape(shape)
        # we need to reset the delta of the shape before extracting the combo shape
        self.blendshape.reset_target(weight=w)
        if invert_shape:
            # extracting the combo shape
            inverted_shape = cmds.invertShape(self.base_mesh, mesh)
            self.blendshape.connect_mesh_to_target(w.id, inverted_shape)
            cmds.delete(inverted_shape)
        else:
            self.blendshape.connect_mesh_to_target(w.id, mesh)
            self.blendshape.disconnect_mesh_from_target(w.id)
        return return_value

    def add_split_map_attribute_group(self, group_name: str):
        """
        Add a split map attribute group to the Blue Steel rig
        Parameters:
            group_name (str): The name of the group to add
        Returns:
            str: The name of the group
        Example:
            >>> blue_steel = BlueSteelEditor.create_new("myMesh")
            >>> split_map_grp = blue_steel.add_split_map_attribute_group("mySplitMapGroup")

        """
        if cmds.objExists(group_name):
            raise ValueError(f"Group {group_name} already exist")
        split_attr_grp = attrUtils.create_attribute_grp(group_name)
        cmds.parent(split_attr_grp, self.split_attr_grp)
        self.container.add_member(split_attr_grp)
        return split_attr_grp

    def get_shapes_with_zero_delta(self):
        """
        Get all the shapes with zero delta from the blendshape.
        Returns:
            list: A list of Shape instances with zero delta.
        """
        self.sync_network() # just rebuilding the network to make sure it's up to date
        zero_delta_shapes = ShapeList([], self.separator)
        for w in self.blendshape.get_weights():
            delta = self.blendshape.get_target_delta(w.id)
            if np.allclose(delta, 0.0, rtol=1e-03, atol=1e-05):
                print(f"Shape '{w}' has zero delta.")
                shape = self.network.get_shape(w)
                if shape and shape.type != "PrimaryShape":
                    zero_delta_shapes.append(shape)
        return zero_delta_shapes


    @staticmethod
    def get_editors():
        """
        Get all the Blue Steel rigs in the scene
        Returns:
            list: A list of BlueSteelEditor containers names
        Example:
            >>> blue_steel_editors = BlueSteelEditor.get_editors()

        """
        return attrUtils.get_nodes_by_tag("BlueSteelEditorMain")


    @staticmethod
    def add_new_blendshape_to_container(blendshape_name:str,
                                        mesh_name: str,
                                        container: Container,
                                        message_attr: str,
                                        parent_directory_index: int = 0) -> str:
        """
        Add a blendshape to an existing Blue Steel rig
        Parameters:
            mesh_name (str): The name of the mesh to add as a blendshape
            container (Container): The BlueSteelEditor container
            message_attr (str): The message attribute of the blendshape
        Returns:
            str: The Blendshape instance
        Example:
            >>> container = Container("myMesh_BlueSteelEditor")
            >>> blendshape = BlueSteelEditor.add_new_blendshape_to_container("myBlendshape", container)

        """
        if cmds.objExists(blendshape_name):
            raise ValueError(f"Blendshape {blendshape_name} already exists")
        blendshape_node = cmds.blendShape(mesh_name, name=blendshape_name, foc=True)[0]
        # getting the layer id of the blendshape
        # this is the identifier of the blendshape in the shape editor
        layer_id = cmds.getAttr(f"{blendshape_node}.midLayerId")
        # getting the children of the current layer id
        root_children = cmds.getAttr("shapeEditorManager.blendShapeDirectory[0].childIndices") or []
        if layer_id in root_children:
            root_children.remove(layer_id)
        cmds.setAttr("shapeEditorManager.blendShapeDirectory[0].childIndices",
                     root_children,
                     type="Int32Array")
        parent_child_attr = f"shapeEditorManager.blendShapeDirectory[{parent_directory_index}].childIndices"
        parent_dir_children = cmds.getAttr(parent_child_attr) or []
        if layer_id not in parent_dir_children:
            parent_dir_children.append(layer_id)
        cmds.setAttr(parent_child_attr,
                     parent_dir_children,
                     type="Int32Array")
        cmds.setAttr(f"{blendshape_node}.midLayerParent", parent_directory_index)
        attrUtils.add_message_attr(container.name, message_attr, blendshape_node)
        container.add_member(blendshape_node)
        return blendshape_node

    @classmethod
    @undoable
    def create_new(cls, editor_name: str,mesh_name: str, separator: str = ENVIRONMENT.SEPARATOR):
        """
        Create a new Blue Steel rig
        Parameters:
            mesh_name (str): The name of the mesh to rig
        Returns:
            BlueSteelEditor: The BlueSteelEditor instance
        Example:
            >>> blue_steel = BlueSteelEditor.create_new("myMesh")

        """
        stored_selection = cmds.ls(selection=True)
        if not cmds.objExists(mesh_name):
            raise ValueError(f"Mesh {mesh_name} does not exist")

        container_name = f"{editor_name}_{ENVIRONMENT.EDITOR_NAME_SUFFIX}"
        container = Container.create(container_name)
        container_name = container.name
        # node network container
        node_network_container_name = f"{editor_name}_nodeNetwork"
        if cmds.objExists(node_network_container_name):
            raise ValueError(f"Node network container {node_network_container_name} already exists")
        network_container = Container.create(node_network_container_name)
        network_container.set_icon("node_network_icon.svg")
        # add a message attribute to link the base mesh to the container
        attrUtils.add_message_attr(container.name, ENVIRONMENT.BASE_MESH_STRING_IDENTIFIER, mesh_name)
        attrUtils.add_message_attr(container.name, ENVIRONMENT.NODE_NETWORK_CONTAINER_STRING_IDENTIFIER, network_container.name)
        attrUtils.add_tag(container.name, "lockedShapes", "")
        container.add_member(network_container.name)
        # create the split map edit mesh attribute
        attrUtils.add_message_attr(container.name, ENVIRONMENT.SPLIT_MAP_EDIT_MESH_ATTR_STRING_IDENTIFIER)

        editor_group_name = f"{editor_name}_Blendshapes_GRP"
        editor_grp_id = cls.add_shape_editor_directory(editor_group_name)

        blendshape_names_suffixes = ["mainBlendshape","splitBlendshape", "workBlendshape"]
        message_attributes = [ENVIRONMENT.MAIN_BLENDSHAPE_STRING_IDENTIFIER,
                               ENVIRONMENT.SPLIT_BLENDSHAPE_STRING_IDENTIFIER,
                               ENVIRONMENT.WORK_BLENDSHAPE_STRING_IDENTIFIER]
        # create the blendshape node blendshape.
        for suffix, message_attr in zip(blendshape_names_suffixes, message_attributes):
            blendshape_name = f"{editor_name}_{suffix}"
            cls.add_new_blendshape_to_container(blendshape_name=blendshape_name,
                                                mesh_name=mesh_name,
                                                container=container,
                                                message_attr=message_attr,
                                                parent_directory_index=editor_grp_id)
            if suffix == "mainBlendshape":
                # adding the target groups to the blendshape editor
                blendshape = Blendshape(blendshape_name)
                blendshape.add_target_dir(ENVIRONMENT.PRIMARY_SHAPES_GRP_NAME)
                blendshape.add_target_dir(ENVIRONMENT.INBETWEEN_SHAPES_GRP_NAME)
                blendshape.add_target_dir(ENVIRONMENT.COMBO_SHAPES_GRP_NAME)
                
        # create the controls group node
        face_ctrl_name = f"{editor_name}_face_CTRL"
        if cmds.objExists(face_ctrl_name):
            raise ValueError(f"Face control {face_ctrl_name} already exists")
        face_ctrl = attrUtils.create_attribute_grp(face_ctrl_name, lock_transforms=False)
        # let's show the display handles
        cmds.setAttr(f"{face_ctrl}.displayHandle", 1)
        # let's get the bounding box of the mesh to position the control
        bbox = mayaUtils.get_mesh_bounding_box(mesh_name)
        width = bbox[1][0] - bbox[0][0]
        offset = width * 0.1
        x = bbox[1][0] + offset
        y = (bbox[0][1] + bbox[1][1]) / 2
        z = (bbox[0][2] + bbox[1][2]) / 2
        cmds.setAttr(f"{face_ctrl}.translateX", x)
        cmds.setAttr(f"{face_ctrl}.translateY", y)
        cmds.setAttr(f"{face_ctrl}.translateZ", z)
        container.add_member(face_ctrl)
        attrUtils.add_message_attr(container.name, ENVIRONMENT.FACE_CTRL_STRING_IDENTIFIER, face_ctrl)
        # create the split attribute group node
        split_settings_grp_name = f"{editor_name}_splitSettings_GRP"
        split_settings_grp = attrUtils.create_attribute_grp(split_settings_grp_name)
        container.add_member(split_settings_grp)
        attrUtils.add_message_attr(container.name, ENVIRONMENT.SPLIT_ATTR_GRP_STRING_IDENTIFIER, split_settings_grp)
        # set the icon of the container
        container.set_icon("blue_steel_icon.svg")

        # adding the version and the tag to recognize the container as a Blue Steel rig
        attrUtils.add_tag(container.name, "BlueSteelEditorMain", ENVIRONMENT.VERSION)
        # restoring the selection
        if stored_selection:
            cmds.select(stored_selection, replace=True)
        else:
            cmds.select(clear=True)
        editor = BlueSteelEditor(container.name, separator=separator)
        return editor

    @classmethod
    def add_shape_editor_directory(cls, group_name: str):
        """
        Add a directory to the shape editor for Blue Steel blendshapes
        Parameters:
            group_name (str): The name of the group to add
        Returns:
            int: The index of the new directory
        Example:
            >>> dir_index = BlueSteelEditor.add_shape_editor_directory("myBlueSteelShapes_GRP")

        """
        dir_id = attrUtils.get_next_available_index("shapeEditorManager.blendShapeDirectory")
        # adding dir to the shape editor main group children
        root_children = cmds.getAttr("shapeEditorManager.blendShapeDirectory[0].childIndices") or []
        root_children.append(-dir_id)
        cmds.setAttr("shapeEditorManager.blendShapeDirectory[0].childIndices",
                     root_children,
                     type="Int32Array")
        # renaming the group
        cmds.setAttr(f"shapeEditorManager.blendShapeDirectory[{dir_id}].directoryName",
                     group_name, type="string")
        return dir_id

    @classmethod
    def remove_shape_editor_directory(cls, dir_index: int):
        """
        Remove a directory from the shape editor
        Parameters:
            dir_index (int): The index of the directory to remove
        Returns:
            None
        Example:
            >>> BlueSteelEditor.remove_shape_editor_directory(3)
        """
        if dir_index == 0 or dir_index is None:
            return  # cannot remove the root directory
        # moving the children of the directory we are about to remove to the root directory
        parent_dir_index = cmds.getAttr(f"shapeEditorManager.blendShapeDirectory[{dir_index}].parentIndex")
        parent_children = cmds.getAttr(f"shapeEditorManager.blendShapeDirectory[{parent_dir_index}].childIndices") or []
        if -dir_index in parent_children:
            parent_children.remove(-dir_index)
        # reparenting the children of the directory to be removed to the root directory
        dir_children = cmds.getAttr(f"shapeEditorManager.blendShapeDirectory[{dir_index}].childIndices") or []
        parent_children.extend(dir_children)
        cmds.setAttr(f"shapeEditorManager.blendShapeDirectory[{parent_dir_index}].childIndices",
                     parent_children,
                     type="Int32Array")
        # deleting the directory
        cmds.removeMultiInstance(f"shapeEditorManager.blendShapeDirectory[{dir_index}]")


    @classmethod
    def rename_editor(cls, old_name: str, new_name: str)-> str:
        """
        Rename the editor and all its associated nodes.
        Parameters:
            old_name (str): The current name of the editor
            new_name (str): The new name for the editor
        Returns:
            str: The new name of the editor
        """
        if not cmds.objExists(old_name):
            raise ValueError(f"Editor '{old_name}' does not exist.")
        old_editor = BlueSteelEditor(old_name)
        # let's rename all the blendshape driver nodes
        weights = old_editor.blendshape.get_weights()
        for w in weights:
            driver = old_editor.blendshape.get_weight_driver(w)
            # check if this node is in the node network container
            if driver and cmds.objExists(driver) and driver in old_editor.node_network_container.members:
                driver_type = cmds.nodeType(driver)  # just to make sure the node exists
                new_driver_name = f"{new_name}_{w}_{driver_type}"
                cmds.rename(driver, new_driver_name)
        # renaming the linked nodes
        for link in [ENVIRONMENT.MAIN_BLENDSHAPE_STRING_IDENTIFIER,
                     ENVIRONMENT.SPLIT_BLENDSHAPE_STRING_IDENTIFIER,
                     ENVIRONMENT.WORK_BLENDSHAPE_STRING_IDENTIFIER,
                     ENVIRONMENT.SPLIT_ATTR_GRP_STRING_IDENTIFIER,
                     ENVIRONMENT.NODE_NETWORK_CONTAINER_STRING_IDENTIFIER]:
            node_name = attrUtils.get_message_attr(old_editor.container.name, link)
            if node_name:
                new_node_name = f"{new_name}_{link}"
                cmds.rename(node_name, new_node_name)
        # renaming the container
        new_container_name = cmds.rename(old_editor.container.name, f"{new_name}_{ENVIRONMENT.EDITOR_NAME_SUFFIX}")
        return new_container_name
            
            
        

    #############################################################################################
    # Nodes management this could be refactored into a set of functions or a separate class
    #############################################################################################
    # remapValue node for inbetween shapes

    def create_combo_node(self, shape: Shape):
        """Create a combo node for the given combo shape.
        Parameters:
            shape (Shape): The combo shape to create the combo node for
        """
        if shape.type not in ["ComboShape", "ComboInbetweenShape"]:
            raise ValueError(f"Shape {shape} is not a ComboShape or ComboInbetweenShape")
        # first we need to check if the combo node already exists
        combo_node_name = f"{self.editor_base_name}_{shape}_combinationShape"
        combo_node = cmds.createNode("combinationShape", name=combo_node_name)
        for i, parent in enumerate(shape.parents):
            cmds.connectAttr(f"{self.blendshape.name}.{parent}", f"{combo_node}.inputWeight[{i}]", force=True)
        cmds.connectAttr(f"{combo_node}.outputWeight", f"{self.blendshape.name}.{shape}", force=True)
        # add the combo node to the node network container
        self.node_network_container.add_member(combo_node)
        return combo_node

    def create_remap_value_node(self, shape: Shape):
        """Create a remapValue node for the given inbetween shape.
        This function will also check if there are sibling inbetween shapes and adjust
        the remapValue nodes accordingly.
        Parameters:
            shape (Shape): The inbetween shape to create the remapValue node for
        """
        if shape.type != "InbetweenShape":
            raise ValueError(f"Shape {shape} is not an InbetweenShape")
        # we also need to check if there is a blendshape target for this shape
        w = self.blendshape.get_weight_by_name(shape)
        if w is None:
            raise ValueError(f"Shape {shape} does not have a blendshape target")
        # first we need to check if the remapValue node already exists
        remap_node_name = f"{self.editor_base_name}_{shape}_remapValue"
        remap_node = cmds.createNode("remapValue", name=remap_node_name)
        # setting the default values this will be adjusted later.
        cmds.setAttr(f"{remap_node}.value[0].value_Position", 0.0)
        cmds.setAttr(f"{remap_node}.value[0].value_FloatValue", 0.0)

        cmds.setAttr(f"{remap_node}.value[1].value_Position", 0.5)
        cmds.setAttr(f"{remap_node}.value[1].value_FloatValue", 1.0)

        cmds.setAttr(f"{remap_node}.value[2].value_Position", 1.0)
        cmds.setAttr(f"{remap_node}.value[2].value_FloatValue", 0.0)
        # now we need to connect the remapValue node to the blendshape node
        primary = shape.primaries[0]
        cmds.connectAttr(f"{self.blendshape.name}.{primary}", f"{remap_node}.inputValue", force=True)
        cmds.connectAttr(f"{remap_node}.outValue", f"{self.blendshape.name}.{w}", force=True)
        # add the node to the node network container
        self.node_network_container.add_member(remap_node)
        return remap_node

    def update_remap_nodes_values(self, shape: Shape):
        """Set the remapValue node values for the given inbetween shape.
        This function will also check if there are sibling inbetween shapes and adjust
        the remapValue nodes accordingly.
        Parameters:
            shape (Shape): The inbetween shape to set the remapValue node values for
        """
        if shape.type != "PrimaryShape":
            raise ValueError(f"Shape {shape} is not a PrimaryShape")
        # we need to find all the inbetween shapes for this primary shape
        inbetweens = self.network.get_inbetween_shapes_for_primary(shape)
        # we need to get the first inbetween
        for i in range(len(inbetweens)):
            previous = inbetweens[i-1] if i > 0 else None
            current = inbetweens[i]
            next = inbetweens[i+1] if i < len(inbetweens)-1 else None
            w = self.blendshape.get_weight_by_name(current)
            if w is None:
                raise ValueError(f"Shape {current} does not have a blendshape target")
            driver = self.blendshape.get_weight_driver(w)
            remap_node = driver if driver and cmds.nodeType(driver) == "remapValue" else None
            if remap_node is None:
                raise ValueError(f"Shape {current} does not have a remapValue node")
            previous_position = previous.values[0] if previous else 0.0
            current_position = current.values[0]
            next_position = next.values[0] if next else 1.0
            # setting the remapPosition based on the shapes values
            cmds.setAttr(f"{remap_node}.value[0].value_Position", previous_position)
            cmds.setAttr(f"{remap_node}.value[1].value_Position", current_position)
            cmds.setAttr(f"{remap_node}.value[2].value_Position", next_position)


    @undoable
    def prepare_for_publishing(self):
        """Prepare the rig for publishing by:
         - Unmuting all the shapes.
         - Zero out all the shapes.
         - Remove the main blendshape node and the face control from the container.
         - Remove all the nodes in the node network container from the container.
         - Set the blendshape midlayer parent to 0 to unparent it from the shape editor directory.
         - Delete the container and all the members left in it."""
        self.unmute_all_shapes()
        self.zero_out()
        # we need to parentthe blendshape node mid parent layer to the group 0 in the shape editor to unparent it from the shape editor directory
        self.blendshape.set_mid_layer_parent(0)
        # we need to remove all the nodes in the node network container from the container
        self.container.remove_member(self.node_network_container.name)
        for member in self.node_network_container.members:
            self.node_network_container.remove_member(member)
        # we need to remove the blendshape node from the container
        self.container.remove_member(self.blendshape.name)
        self.container.remove_member(self.face_ctrl)
        cmds.delete(self.node_network_container.name)
        cmds.delete(self.container.name)
        
        # we need to pull out the 

    # CUSTOM SHAPES COLORING
    def _add_custom_shapes_color_attribute(self):
        """Add a custom attribute to the container to store the custom shapes color.
        The attribute is a JSON string mapping shape names to colors in the format "#RRGGBB".
        """
        if not cmds.attributeQuery(ENVIRONMENT.CUSTOM_SHAPES_COLOR_ATTR_STRING_IDENTIFIER, node=self.container.name, exists=True):
            cmds.addAttr(self.container.name, longName=ENVIRONMENT.CUSTOM_SHAPES_COLOR_ATTR_STRING_IDENTIFIER, dataType="string")
            cmds.setAttr(f"{self.container.name}.{ENVIRONMENT.CUSTOM_SHAPES_COLOR_ATTR_STRING_IDENTIFIER}", "", type="string")

    def read_custom_shapes_colors(self) -> dict:
        """ Reads the custom shapes color attribute string and returns adictionary
        with the name of the shape as key and the color as value in the format "#RRGGBB"
        Returns:
            dict: A dictionary with the name of the shape as key and the color as value in the format "#RRGGBB"
        """
        color_attr = ENVIRONMENT.CUSTOM_SHAPES_COLOR_ATTR_STRING_IDENTIFIER
        if not cmds.attributeQuery(color_attr, node=self.container.name, exists=True):
            return {}
        color_dict = attrUtils.read_json_attr(self.container.name, color_attr) or {}
        return color_dict

    def write_custom_shapes_colors(self, color_dict: dict):
        """ Writes the custom shapes color attribute string from a dictionary
        with the name of the shape as key and the color as value in the format "#RRGGBB"
        Parameters:
            color_dict (dict): A dictionary with the name of the shape as key and the color as value in the format "#RRGGBB"
        """
        color_attr = ENVIRONMENT.CUSTOM_SHAPES_COLOR_ATTR_STRING_IDENTIFIER
        if not cmds.attributeQuery(color_attr, node=self.container.name, exists=True):
            self._add_custom_shapes_color_attribute()
        attrUtils.write_json_attr(self.container.name, color_attr, color_dict)

    def clear_custom_shapes_colors(self):
        """ Clear the custom shapes color attribute string
        """
        self.write_custom_shapes_colors({})

    def set_shape_custom_color(self, shape_name: str, color: str):
        """Set a custom color for a shape.
        Parameters:
            shape_name (str): The name of the shape to set the color for.
            color (str): A string with the color in the format "#RRGGBB".
        """
        if not isinstance(color, str) or not color.startswith("#") or len(color) != 7:
            raise ValueError("Color must be a string in the format '#RRGGBB'")
        color_dict = self.read_custom_shapes_colors()
        color_dict[shape_name] = color
        self.write_custom_shapes_colors(color_dict)

    def remove_shape_custom_color(self, shape_name: str):
        """Remove a custom color for a shape.
        Parameters:
            shape_name (str): The name of the shape to remove the color for.
        """
        color_dict = self.read_custom_shapes_colors()
        if shape_name in color_dict:
            del color_dict[shape_name]
            self.write_custom_shapes_colors(color_dict)

    # SPLIT MAPS
    def _sync_up_split_maps_attributes(self):
        """ Sync up the split groups assignments attributes in the
        split settings node with the current primaries
        """
        self._add_split_group_attribute()
        self._remove_legacy_split_maps_order_attribute()
        self.sync_network() # just rebuilding the network to make sure it's up to date
        if self.split_attr_grp is None or not cmds.objExists(self.split_attr_grp):
            raise ValueError("Split attribute group does not exist")
        # get only user-defined enum attributes in the split attribute group
        attrs = [
            attr for attr in (cmds.listAttr(self.split_attr_grp, userDefined=True) or [])
            if cmds.getAttr(f"{self.split_attr_grp}.{attr}", type=True) == "enum"
        ]
        # get the primaries in the network
        primaries = self.network.get_primary_shapes()
        # remove any attributes that are not in the primaries
        for attr in attrs:
            if attr not in primaries:
                cmds.deleteAttr(f"{self.split_attr_grp}.{attr}")
        # add any primaries that are not in the attributes
        for primary in primaries:
            if primary not in attrs:
                self.add_primary_split_map_attribute(primary)
        self.update_split_map_attributes_from_groups()

    def get_primary_split_group(self, primary: str) -> str:
        """Get the split group assigned to a primary shape.
        Parameters:
            primary (str): The name of the primary shape to get the split group for.
        Returns:
            str: The name of the split group assigned to the primary shape.
        """
        if self.split_attr_grp is None or not cmds.objExists(self.split_attr_grp):
            raise ValueError("Split attribute group does not exist")
        if not cmds.attributeQuery(primary, node=self.split_attr_grp, exists=True):
            raise ValueError(f"Primary {primary} does not have an attribute in the split settings node")
        enum_index = int(cmds.getAttr(f"{self.split_attr_grp}.{primary}"))
        enum_values = cmds.attributeQuery(primary, node=self.split_attr_grp, listEnum=True) or [""]
        enum_labels = enum_values[0].split(":") if enum_values[0] else []
        return enum_labels[enum_index] if enum_index < len(enum_labels) else "NoSplit"

    @undoable
    def set_primaries_split_group(self, primaries: list, group: str):
        """Set the split group assigned to a primary shape.
        Parameters:
            primaries (list): The names of the primary shapes to set the split group for.
            group (str): The name of the split group to assign to the primary shape.
        """
        if group is None or group == "":
            group = "NoSplit"
        if self.split_attr_grp is None or not cmds.objExists(self.split_attr_grp):
            raise ValueError("Split attribute group does not exist")
        for primary in primaries:
            if not cmds.attributeQuery(primary, node=self.split_attr_grp, exists=True):
                raise ValueError(f"Primary {primary} does not have an attribute in the split settings node")
            enum_values = cmds.attributeQuery(primary, node=self.split_attr_grp, listEnum=True) or [""]
            enum_labels = enum_values[0].split(":") if enum_values[0] else []
            if group not in enum_labels:
                raise ValueError(f"Group {group} is not a valid split group for primary {primary}")
            enum_index = enum_labels.index(group)
            cmds.setAttr(f"{self.split_attr_grp}.{primary}", enum_index)

    def update_split_map_attributes_from_groups(self):
        """Update all primary split-map enum attributes from split groups.

        The currently selected enum label is preserved when still available.
        If a selected label no longer exists, it falls back to ``NoSplit``.
        """
        if self.split_attr_grp is None or not cmds.objExists(self.split_attr_grp):
            raise ValueError("Split attribute group does not exist")

        split_groups = self.read_split_groups_attributes()
        enum_labels = ["NoSplit"] + [str(name) for name in split_groups.keys()]
        enum_labels = [label.replace(":", "_") for label in enum_labels]
        enum_name = ":".join(enum_labels)

        attrs = cmds.listAttr(self.split_attr_grp, userDefined=True) or []
        for attr in attrs:
            if attr == ENVIRONMENT.SPLIT_GRP_ATTR_STRING_IDENTIFIER:
                continue

            attr_full = f"{self.split_attr_grp}.{attr}"
            if cmds.getAttr(attr_full, type=True) != "enum":
                continue

            current_index = int(cmds.getAttr(attr_full))
            old_enum_values = cmds.attributeQuery(attr, node=self.split_attr_grp, listEnum=True) or [""]
            old_labels = old_enum_values[0].split(":") if old_enum_values[0] else []
            current_label = old_labels[current_index] if current_index < len(old_labels) else "NoSplit"

            cmds.addAttr(attr_full, edit=True, enumName=enum_name)
            new_index = enum_labels.index(current_label) if current_label in enum_labels else 0
            cmds.setAttr(attr_full, new_index)
            cmds.setAttr(attr_full, cb=True)

    def add_primary_split_map_attribute(self, primary: str):
        """Add an enum attribute for a primary shape on the split settings node.

        Index ``0`` is reserved for ``NoSplit`` and the following enum entries map
        to the current split group names.
        Parameters:
            primary (str): The name of the primary shape to add the attribute for.
        """
        if self.split_attr_grp is None or not cmds.objExists(self.split_attr_grp):
            raise ValueError("Split attribute group does not exist")
        if cmds.attributeQuery(primary, node=self.split_attr_grp, exists=True):
            #print(f"Primary {primary} already has an attribute in the split settings node")
            return

        split_groups = self.read_split_groups_attributes()
        enum_labels = ["NoSplit"] + list(split_groups.keys())
        enum_name = ":".join(str(label).replace(":", "_") for label in enum_labels)

        cmds.addAttr(self.split_attr_grp,
                     longName=primary,
                     attributeType="enum",
                     enumName=enum_name,
                     defaultValue=0)
        cmds.setAttr(f"{self.split_attr_grp}.{primary}", cb=True)

    def setup_face_ctrl_sorting_attribute(self):
        if not cmds.attributeQuery(ENVIRONMENT.FACE_CTRL_SORTING_ATTR_STRING_IDENTIFIER,
                                   node=self.container.name, exists=True):
            self._add_face_ctrl_sorting_attribute()

    def setup_work_shape_sorting_attribute(self):
        """Create the persisted Work Shapes ordering attribute when missing."""
        if not cmds.attributeQuery(ENVIRONMENT.WORK_SHAPE_SORTING_ATTR_STRING_IDENTIFIER,
                                   node=self.container.name, exists=True):
            self._add_work_shape_sorting_attribute()


    def read_sorting_attribute(self, attr_name: str) -> dict:
        """Read one JSON sorting attribute from the container.

        Parameters:
            attr_name (str): Container attribute name to decode.

        Returns:
            dict: The decoded JSON payload (or ``{}`` / ``[]`` when empty).
        """
        if self.container is None or not cmds.objExists(self.container.name):
            raise ValueError("Container does not exist")
        if not cmds.attributeQuery(attr_name, node=self.container.name, exists=True):
            raise ValueError(f"Sorting attribute '{attr_name}' does not exist")
        return attrUtils.read_json_attr(self.container.name, attr_name)

    def write_sorting_attribute(self, attr_name: str, data: dict):
        """Write one JSON sorting attribute onto the container.

        Parameters:
            attr_name (str): Container attribute name to encode.
            data (dict): JSON-serializable payload.
        """
        if self.container is None or not cmds.objExists(self.container.name):
            raise ValueError("Container does not exist")
        if not cmds.attributeQuery(attr_name, node=self.container.name, exists=True):
            raise ValueError(f"Sorting attribute '{attr_name}' does not exist")
        attrUtils.write_json_attr(self.container.name, attr_name, data)

    def read_face_ctrl_sorting_attribute(self) -> dict:
        return self.read_sorting_attribute(ENVIRONMENT.FACE_CTRL_SORTING_ATTR_STRING_IDENTIFIER)

    def write_face_ctrl_sorting_attribute(self, data: dict):
        self.write_sorting_attribute(ENVIRONMENT.FACE_CTRL_SORTING_ATTR_STRING_IDENTIFIER, data)

    def read_work_shape_sorting_attribute(self) -> dict:
        return self.read_sorting_attribute(ENVIRONMENT.WORK_SHAPE_SORTING_ATTR_STRING_IDENTIFIER)

    def write_work_shape_sorting_attribute(self, data: dict):
        self.write_sorting_attribute(ENVIRONMENT.WORK_SHAPE_SORTING_ATTR_STRING_IDENTIFIER, data)

    def _face_ctrl_sorting_store(self) -> TreeViewOrderingManager:
        """Return a store loaded from the container sorting attribute.

        New primaries are inserted alphabetically among their sibling leaves so
        the Primaries panel shows freshly added shapes in name order.

        Returns:
            TreeViewOrderingManager: The current ordering/grouping tree.
        """
        store = TreeViewOrderingManager(sort_new_primaries=True)
        try:
            store.load(self)
        except Exception:
            store.from_dict(None)
        return store

    def _work_shape_sorting_store(self) -> TreeViewOrderingManager:
        """Return a Work Shapes ordering store loaded from its attribute.

        Returns:
            TreeViewOrderingManager: The current Work Shapes ordering/grouping tree.
        """
        store = TreeViewOrderingManager(ENVIRONMENT.WORK_SHAPE_SORTING_ATTR_STRING_IDENTIFIER)
        try:
            store.load(self)
        except Exception:
            store.from_dict(None)
        return store

    def _add_work_shape_to_sorting(self, work_shape_name: str) -> None:
        """Append a newly added work shape to the persisted sorting tree.

        Parameters:
            work_shape_name (str): The work shape name that was added.
        """
        try:
            store = self._work_shape_sorting_store()
            if store.add_primary(str(work_shape_name)):
                store.save(self)
        except Exception as exc:
            if VERBOSE:
                print(f"Could not update work shape sorting for '{work_shape_name}': {exc}")

    def _place_work_shape_after_in_sorting(self, work_shape_name: str, after_name: str) -> None:
        """Place a work shape immediately after another in the persisted tree.

        Keeps the moved shape at the same level, and inside the same group, as
        the shape it follows. Both names must already exist in the
        ``workShapeSorting`` tree; when either is missing the persisted order is
        left untouched so callers that ran before the tree was populated still
        work.

        Parameters:
            work_shape_name (str): The work shape to reposition.
            after_name (str): The work shape the first should follow.

        Returns:
            None
        """
        try:
            store = self._work_shape_sorting_store()
            if not store.contains(str(work_shape_name)) or not store.contains(str(after_name)):
                return
            if store.move([str(work_shape_name)], str(after_name), "after"):
                store.save(self)
        except Exception as exc:
            if VERBOSE:
                print(f"Could not reorder work shape '{work_shape_name}' after '{after_name}': {exc}")

    def _remove_work_shapes_from_sorting(self, work_shape_names) -> None:
        """Remove work shapes from the persisted sorting tree.

        Parameters:
            work_shape_names (Iterable[str]): Work shape names that were removed.
        """
        try:
            store = self._work_shape_sorting_store()
            changed = False
            for work_shape_name in work_shape_names:
                if store.remove(str(work_shape_name)):
                    changed = True
            if changed:
                store.save(self)
        except Exception as exc:
            if VERBOSE:
                print(f"Could not update work shape sorting after removal: {exc}")

    def _rename_work_shape_in_sorting(self, old_name: str, new_name: str) -> None:
        """Rename a work shape entry in the persisted sorting tree.

        Parameters:
            old_name (str): Previous work shape name.
            new_name (str): New work shape name.
        """
        try:
            store = self._work_shape_sorting_store()
            if store.rename(str(old_name), str(new_name)):
                store.save(self)
        except Exception as exc:
            if VERBOSE:
                print(f"Could not update work shape sorting rename: {exc}")

    def _add_primary_to_face_ctrl_sorting(self, primary_name: str) -> None:
        """Insert a newly added primary into the persisted sorting tree.

        The store places the primary alphabetically among its sibling primaries,
        so the Primaries panel does not park new shapes at the bottom.

        Parameters:
            primary_name (str): The primary shape name that was added.

        Returns:
            None
        """
        try:
            store = self._face_ctrl_sorting_store()
            if store.add_primary(str(primary_name)):
                store.save(self)
        except Exception as exc:
            if VERBOSE:
                print(f"Could not update face control sorting for '{primary_name}': {exc}")

    def _remove_primaries_from_face_ctrl_sorting(self, primary_names) -> None:
        """Remove primaries from the persisted sorting tree.

        Parameters:
            primary_names (Iterable[str]): Primary names that were removed.

        Returns:
            None
        """
        try:
            store = self._face_ctrl_sorting_store()
            changed = False
            for primary_name in primary_names:
                if store.remove(str(primary_name)):
                    changed = True
            if changed:
                store.save(self)
        except Exception as exc:
            if VERBOSE:
                print(f"Could not update face control sorting after removal: {exc}")

    def _rename_primary_in_face_ctrl_sorting(self, old_name: str, new_name: str) -> None:
        """Rename a primary entry in the persisted sorting tree.

        Parameters:
            old_name (str): Previous primary name.
            new_name (str): New primary name.

        Returns:
            None
        """
        try:
            store = self._face_ctrl_sorting_store()
            if store.rename(str(old_name), str(new_name)):
                store.save(self)
        except Exception as exc:
            if VERBOSE:
                print(f"Could not update face control sorting rename: {exc}")

    def _add_face_ctrl_sorting_attribute(self):
        """ add a string attribute that contains a json format dictionary with the order of the face controls.
        The attribute will be added to the container.
        This attribute will store the order of the face controls in JSON format
        [(attribute_name,attribute_path)...].
        """
        # check if the split group attriute node exists
        if self.container is None or not cmds.objExists(self.container.name):
            raise ValueError("Container does not exist")
        # check if the attribute already exists
        attr = ENVIRONMENT.FACE_CTRL_SORTING_ATTR_STRING_IDENTIFIER
        face_ctrl_sorting_attribute = attrUtils.add_string_attr(node = self.container.name,
                                                               attr_name = attr,
                                                               default_value = "{}")


        return face_ctrl_sorting_attribute

    def _add_work_shape_sorting_attribute(self):
        """Add the JSON string attribute storing Work Shapes ordering.

        Mirrors :meth:`_add_face_ctrl_sorting_attribute` but targets the Work
        Shapes tree so both panels keep independent orderings.
        """
        if self.container is None or not cmds.objExists(self.container.name):
            raise ValueError("Container does not exist")
        attr = ENVIRONMENT.WORK_SHAPE_SORTING_ATTR_STRING_IDENTIFIER
        work_shape_sorting_attribute = attrUtils.add_string_attr(node = self.container.name,
                                                                attr_name = attr,
                                                                default_value = "{}")
        return work_shape_sorting_attribute

    def _remove_legacy_split_maps_order_attribute(self):
        """ delete the legacy split maps order attribute from the split settings node.
        The attribute stored a display order that was never used by the split process.
        """
        if self.split_attr_grp is None or not cmds.objExists(self.split_attr_grp):
            raise ValueError("Split attribute group does not exist")
        if cmds.attributeQuery(_LEGACY_SPLIT_MAPS_ORDER_ATTR, node=self.split_attr_grp, exists=True):
            cmds.deleteAttr(f"{self.split_attr_grp}.{_LEGACY_SPLIT_MAPS_ORDER_ATTR}")

    def _add_split_group_attribute(self):
        """ add a string attribute that contains a json format dictionary with the name of the group
        and the list of split maps assigned to that group. The attribute will be added to the split settings node.
        """
        # print("Adding split groups attribute to the split settings node")
        # check if the split group attriute node exists
        if self.split_attr_grp is None or not cmds.objExists(self.split_attr_grp):
            raise ValueError("Split attribute group does not exist")
        # check if the attribute already exists
        group_attribute = attrUtils.add_string_attr(self.split_attr_grp,
                                                    ENVIRONMENT.SPLIT_GRP_ATTR_STRING_IDENTIFIER,
                                                    "{}")

    def _ensure_split_shape_name_item_in_groups(self):
        """
        Just a quick sanity check to ensure that the split shape name item is in the split groups.
        """
        fixed_attributes = self.read_split_groups_attributes()
        for group, split_maps in fixed_attributes.items():
            if ENVIRONMENT.SHAPE_NAME_STR not in split_maps:
                split_maps.insert(0, ENVIRONMENT.SHAPE_NAME_STR)
                fixed_attributes[group] = split_maps
        self.write_split_groups_attributes(fixed_attributes)

    def read_split_groups_attributes(self) -> dict:
        """ read the split groups attribute and return a dictionary with the name of the group
        and the list of split maps assigned to that group.
        Returns:
            dict: A dictionary with the name of the group and the list of split maps assigned to that group.
        """
        if self.split_attr_grp is None or not cmds.objExists(self.split_attr_grp):
            raise ValueError("Split attribute group does not exist")
        if not cmds.attributeQuery(ENVIRONMENT.SPLIT_GRP_ATTR_STRING_IDENTIFIER, node=self.split_attr_grp, exists=True):
            raise ValueError("Split groups attribute does not exist")
        return attrUtils.read_json_attr(self.split_attr_grp, ENVIRONMENT.SPLIT_GRP_ATTR_STRING_IDENTIFIER) or {}

    def get_edit_split_map_weights(self) -> list:
        """ get the weights of a split map in the edit_blendshape.
        Parameters:
            split_map_name (str): The name of the split map.
        Returns:
            list: A list of weights for the split map.
        """
        if self.split_map_edit_blendshape is None or not cmds.objExists(self.split_map_edit_blendshape):
            raise ValueError("Split map edit blendshape does not exist")
        split_map_edit_blendshape = Blendshape(self.split_map_edit_blendshape)
        return split_map_edit_blendshape.get_weights()

    def get_edit_split_map_areas(self) -> list:
        """ get the areas of a split map in the edit_blendshape.
        Parameters:
            split_map_name (str): The name of the split map.
        Returns:
            list: A list of areas for the split map.
        """
        edit_weights = self.get_edit_split_map_weights()
        areas = [w.split("_")[-1] for w in edit_weights]
        return areas

    def get_split_map_areas(self, split_map_name: str) -> list:
        """ get the areas of a split map in the split_blendshape.
        Parameters:
            split_map_name (str): The name of the split map.
        Returns:
            list: A list of areas for the split map.
        """
        areas = []
        split_map_dir = self.split_blendshape.get_target_dirs_by_name(split_map_name)
        if not split_map_dir:
            raise ValueError(f"Split map {split_map_name} does not have a target directory")
        if len(split_map_dir) > 1:
            raise ValueError(f"Split map has multiple target directories named {split_map_name}.")
        child_target_dirs = self.split_blendshape.get_target_dir_child_target_dirs(split_map_dir[0])
        for child_dir in child_target_dirs:
            areas.append(child_dir.name)
        return areas

    def normalize_split_map_weights(self, split_map_name: str):
        """ normalize the weights of a split map in the split_blendshape.
        Parameters:
            split_map_name (str): The name of the split map.
        """
        split_map_dir = self.split_blendshape.get_target_dirs_by_name(split_map_name)
        if not split_map_dir:
            raise ValueError(f"Split map {split_map_name} does not have a target directory")
        if len(split_map_dir) > 1:
            raise ValueError(f"Split map has multiple target directories named {split_map_name}.")
        split_map_weights = self.get_split_map_weights(split_map_name)
        print(f"Normalizing weights for split map {split_map_name} with weights: {split_map_weights}")
        self.normalize_shapes_weight_map_values(self.split_blendshape, split_map_weights)

    def normalize_edit_split_map_weights(self):
        """ normalize the weights of a split map in the edit_blendshape.
        Parameters:
            split_map_name (str): The name of the split map.
        """
        if self.split_map_edit_blendshape is None or not cmds.objExists(self.split_map_edit_blendshape):
            raise ValueError("Split map edit blendshape does not exist")
        split_map_edit_blendshape = Blendshape(self.split_map_edit_blendshape)

        spit_map_weights = split_map_edit_blendshape.get_weights()
        self.normalize_shapes_weight_map_values(split_map_edit_blendshape, spit_map_weights)

    def is_split_map_normalized(self, split_map_name: str, tolerance: float = 1e-5) -> bool:
        """Return whether the split-map weights sum to 1.0 at every vertex."""
        split_map_weights = self.get_split_map_weights(split_map_name)
        if not split_map_weights:
            return False

        weight_map_values = [
            self.split_blendshape.get_weight_map_values(weight.id)
            for weight in split_map_weights
        ]
        if not weight_map_values or len(weight_map_values[0]) == 0:
            return False
        vertex_count = len(weight_map_values[0])
        if any(len(values) != vertex_count for values in weight_map_values):
            return False

        weight_sums = np.sum(np.asarray(weight_map_values, dtype=float), axis=0)
        return bool(np.allclose(weight_sums, 1.0, rtol=0.0, atol=tolerance))

    def get_split_map_weights(self, split_map_name: str) -> list:
        """ get the weights of a split map in the split_blendshape.
        Parameters:
            split_map_name (str): The name of the split map.
        Returns:
            list: A list of weights for the split map.
        """
        weights = []
        split_map_dir = self.split_blendshape.get_target_dirs_by_name(split_map_name)
        if not split_map_dir:
            raise ValueError(f"Split map {split_map_name} does not have a target directory")
        if len(split_map_dir) > 1:
            raise ValueError(f"Split map has multiple target directories named {split_map_name}.")
        child_target_dirs = self.split_blendshape.get_target_dir_child_target_dirs(split_map_dir[0])
        for child_dir in child_target_dirs:
            child_weights = self.split_blendshape.get_target_dir_child_weights(child_dir)
            weights.extend(child_weights)
        return weights

    def rename_edit_split_map_edit_blendshape_weight(self, split_map_name: str, old_name: str, new_name: str):
        """ rename the weights of a split map in the split_blendshape and in the edit_blendshape.
        Parameters:
            split_map_name (str): The name of the split map.
            old_name (str): The old name of the weight.
            new_name (str): The new name of the weight.
        """
        if split_map_name != self.get_current_edit_split_map():
            return
        # we need to rename the weight in the edit_blendshape
        old_weight_name = f"{split_map_name}_{old_name}"
        new_weight_name = f"{split_map_name}_{new_name}"
        split_map_edit_blendshape = Blendshape(self.split_map_edit_blendshape)
        old_weight = split_map_edit_blendshape.get_weight_by_name(old_weight_name)
        if old_weight is None:
            raise ValueError(f"Weight {old_weight_name} does not exist in edit blendshape")
        if split_map_edit_blendshape.get_weight_by_name(new_weight_name) is not None:
            raise ValueError(f"Weight {new_weight_name} already exists in edit blendshape")
        split_map_edit_blendshape.rename_weight(old_weight_name, new_weight_name)

    def rename_split_map_weight(self, split_map_name: str, old_name: str, new_name: str):
        """ rename the weights of a split map in the split_blendshape.
        Parameters:
            split_map_name (str): The name of the split map.
            old_name (str): The old name of the weight.
            new_name (str): The new name of the weight.
        """
        old_weight_name = f"{split_map_name}_{old_name}"
        new_weight_name = f"{split_map_name}_{new_name}"
        split_maps_weights = self.get_split_map_weights(split_map_name)
        old_weight = next((w for w in split_maps_weights if w == old_weight_name), None)
        if old_weight is None:
            raise ValueError(f"Weight {old_weight_name} does not exist in split map {split_map_name}")
        if new_weight_name in split_maps_weights:
            raise ValueError(f"Weight {new_weight_name} already exists in split map {split_map_name}")
        # we need to get the target directory for the split map
        split_map_dir = self.split_blendshape.get_weight_parent_directory(old_weight)
        if not split_map_dir:
            raise ValueError(f"Weight {old_weight_name} does not have a target directory")
        self.split_blendshape.rename_target_dir(split_map_dir, new_name)
        self.split_blendshape.rename_weight(old_weight_name, new_weight_name)
  
    def rename_split_map(self, old_name: str, new_name: str):
        """ rename a split map in the split_blendshape and in the split groups attribute.
        Parameters:
            old_name (str): The name of the split map to rename.
            new_name (str): The new name of the split map.
        """
        if old_name not in self.get_split_maps():
            raise ValueError(f"Split map {old_name} does not exist")
        if new_name in self.get_split_maps():
            raise ValueError(f"Split map {new_name} already exists")
        # we need to rename the target directory for the split map
        split_map_dir = self.split_blendshape.get_target_dirs_by_name(old_name)
        if not split_map_dir:
            raise ValueError(f"Split map {old_name} does not have a target directory")
        if len(split_map_dir) > 1:
            raise ValueError(f"Split map has multiple target directories named {old_name}.")
        self.split_blendshape.rename_target_dir(split_map_dir[0], new_name)
        # we need to rename the weights under the split map directory
        child_target_dirs = self.split_blendshape.get_target_dir_child_target_dirs(split_map_dir[0])
        for child_dir in child_target_dirs:
            child_weights = self.split_blendshape.get_target_dir_child_weights(child_dir)
            for child in child_weights:
                new_weight_name = child.replace(old_name, new_name)
                self.split_blendshape.rename_weight(child, new_weight_name)
        # we need to update the split groups attribute
        split_groups = self.read_split_groups_attributes()
        for group, maps in split_groups.items():
            if old_name in maps:
                maps[maps.index(old_name)] = new_name
                split_groups[group] = maps
        self.write_split_groups_attributes(split_groups)

    @undoable
    def delete_split_map(self, split_map_name: str):
        """ delete a split map in the split_blendshape and in the split groups attribute.
        Parameters:
            split_map_name (str): The name of the split map to delete.
        """
        if split_map_name not in self.get_split_maps():
            raise ValueError(f"Split map {split_map_name} does not exist")
        # we need to delete the target directory for the split map
        split_map_dir = self.split_blendshape.get_target_dirs_by_name(split_map_name)
        if not split_map_dir:
            raise ValueError(f"Split map {split_map_name} does not have a target directory")
        if len(split_map_dir) > 1:
            raise ValueError(f"Split map has multiple target directories named {split_map_name}.")
        # we need to remove all the targets under the split map directory before deleting it
        child_target_dirs = self.split_blendshape.get_target_dir_child_target_dirs(split_map_dir[0])
        for child_dir in child_target_dirs:
            child_weights = self.split_blendshape.get_target_dir_child_weights(child_dir)
            for child in child_weights:
                self.split_blendshape.remove_target(child)
            self.split_blendshape.remove_target_dir(child_dir)
        self.split_blendshape.remove_target_dir(split_map_dir[0])
        # we need to update the split groups attribute
        split_groups = self.read_split_groups_attributes()
        # empty_groups = []
        for group, maps in split_groups.items():
            if split_map_name in maps:
                maps.remove(split_map_name)
                split_groups[group] = maps
        self.write_split_groups_attributes(split_groups)
        self.update_split_map_attributes_from_groups()

    def write_split_groups_attributes(self, split_groups: dict):
        """ write the split groups attribute with a dictionary with the name of the group
        and the list of split maps assigned to that group.
        Parameters:
            split_groups (dict): A dictionary with the name of the group and the list of split maps assigned to that group.
        """
        if self.split_attr_grp is None or not cmds.objExists(self.split_attr_grp):
            raise ValueError("Split attribute group does not exist")
        attrUtils.write_json_attr(self.split_attr_grp,
                                  ENVIRONMENT.SPLIT_GRP_ATTR_STRING_IDENTIFIER,
                                  split_groups)

    def get_split_maps(self,) -> list:
        """
        Reads the split_blendshape directories.
        Returns:
            list: A list of split_blendshape directories.
        """
        result = []
        split_maps_target_dirs = self.split_blendshape.get_target_dirs() or []
        for d in split_maps_target_dirs:
            if d.index == 0:
                continue
            if self.split_blendshape.get_target_dir_parent(d) == 0:
                result.append(d.name)
        return result

    def create_split_map(self, split_map_name: str, areas: list = []):
        """
        Create a new split map in the split_blendshape.
        Parameters:
            split_map_name (str): The name of the split map to create.
            areas (list): A list of areas to add to the split map. Default is [].
        Returns:
            str: The name of the created split map.
        """
        if split_map_name in self.get_split_maps():
            raise ValueError(f"Split map {split_map_name} already exists")
        # we need to create a target directory for the split map
        existing_weights = self.split_blendshape.get_weights()
        weight_names = [f"{split_map_name}_{area}" for area in areas]
        for weight in weight_names:
            if weight in existing_weights:
                raise ValueError(f"Weight {weight} already exists in the split_blendshape")
        split_map_dir = self.split_blendshape.add_target_dir(name=split_map_name)
        parent_index = split_map_dir.index
        # we need to add the weights to the split map
        for weight, area in zip(weight_names, areas):
            weight_name_dir = self.split_blendshape.add_target_dir(name=area, parent_index=parent_index)
            self.split_blendshape.add_target(weight, parent_directory=weight_name_dir)
        return split_map_dir.name

    def add_weight_to_split_map_edit_blendshape(self, split_map_name: str, area: str)-> str:
        """
        Add a weight to a split map in the split_blendshape edit blendshape.
        Parameters:
            split_map_name (str): The name of the split map to add the weights to.
            area (str): The name of the weight to add to the split map.
        Returns:
            the newly created weight name in the edit blendshape.
        """
        if self.get_current_edit_split_map() != split_map_name:
            return
        weight_name = f"{split_map_name}_{area}"
        edit_split_blend = Blendshape(self.split_map_edit_blendshape)
        existing_weights = edit_split_blend.get_weights()
        if weight_name not in existing_weights:
            weight =edit_split_blend.add_target(weight_name=weight_name)
            # we need to connect the target to the base mesh
            edit_split_blend.connect_mesh_to_target(weight_id=weight.id, mesh=self.base_mesh)
        return weight

    def preview_split_primary_name(self, split_group_name):
        """
        Preview the split shape names generated for a split group.
        Parameters:
            split_group_name (str): The name of the split group.
        Returns:
            tuple: (primary_name, [split_shape_names]) with one name per area combination.
        """
        primaries = self.network.get_primary_shapes()
        primary_name = primaries[0] if primaries else "shapeName"
        for primary in primaries:
            if self.get_primary_split_group(primary) == split_group_name:
                primary_name = primary
                break

        split_groups = self.read_split_groups_attributes()
        split_maps = split_groups.get(split_group_name)
        if not split_maps or len(split_maps) <= 1:
            raise ValueError(f"Split group {split_group_name} has no split maps")

        # each ordered entry contributes the options that are combined into the final names
        area_options = []
        for i, split_map in enumerate(split_maps):
            if split_map == ENVIRONMENT.SHAPE_NAME_STR:
                # the shape name is capitalized when it is used as a suffix
                shape_token = primary_name if i == 0 else primary_name[0].upper() + primary_name[1:]
                area_options.append([shape_token])
            else:
                areas = self.get_split_map_areas(split_map)
                area_options.append(areas if areas else [""])

        split_names = ["".join(combination) for combination in itertools.product(*area_options)]
        return (primary_name, split_names)

    def get_split_groups_affixes(self):

        split_group_affixes = {}
        split_groups = self.read_split_groups_attributes()
        for split_group in split_groups:
            split_maps = split_groups.get(split_group)
            prefixes = []
            suffixes = []
            processed = prefixes
            for split_map in split_maps:
                if split_map == "<<SHAPE_NAME>>":
                    processed = suffixes
                    continue
                areas = self.get_split_map_areas(split_map)
                processed.append(areas)
            split_group_affixes[split_group] = {
                "prefixes": utilities.combine_affixes(prefixes),
                "suffixes": utilities.combine_affixes(suffixes)
            }
        return split_group_affixes
    
    @undoable
    def add_weight_to_split_map(self, split_map_name: str, area: str)-> Weight:
        """
        Add a weight to a split map in the split_blendshape.
        Parameters:
            split_map_name (str): The name of the split map to add the weights to.
            area (str): The name of the weight to add to the split map.
        Returns:
            Weight: The newly added weight.
        """
        if not re.match(r'^[a-zA-Z]+$', area):
            raise ValueError(f"Area {area} contains invalid characters. "
                             "Only alphabetic characters are allowed.")
        # we need to capitalize the first letter of the area
        split_map_dir = self.split_blendshape.get_target_dirs_by_name(split_map_name)
        if not split_map_dir:
            raise ValueError(f"Split map {split_map_name} does not have a target directory")
        if len(split_map_dir) > 1:
            raise ValueError(f"Split map has multiple target directories named {split_map_name}.")
        parent_index = split_map_dir[0].index
        existing_weights = self.split_blendshape.get_weights()
        weight_name = f"{split_map_name}_{area}"
        if weight_name in existing_weights:
            raise Warning(f"Weight {weight_name} already exists in the split_blendshape")
        # we need to add the weight to the split map
        weight = self.split_blendshape.add_target(weight_name)
        if weight is None:
            raise ValueError(f"Failed to add weight '{weight_name}'")
        weight_name_dir = self.split_blendshape.add_target_dir(name=area, parent_index=parent_index)
        self.split_blendshape.set_weight_parent_directory(weight, weight_name_dir)
        
        
        return weight
    @undoable
    def rename_split_group(self, old_name: str, new_name: str):
        """
        Rename a split group in the split_blendshape.
        Parameters:
            old_name (str): The name of the split group to rename.
            new_name (str): The new name of the split group.
        Returns:
            None
        """
        split_groups = self.read_split_groups_attributes()
        split_groups_association = self.get_primaries_split_groups_association()
        if old_name not in split_groups:
            raise ValueError(f"Split group {old_name} does not exist")
        if new_name in split_groups:
            raise ValueError(f"Split group {new_name} already exists")
        # we need to store the primaries with the old split group name and update them to the new split group name

        # we need to rename the split group
        split_groups[new_name] = split_groups.pop(old_name)
        self.write_split_groups_attributes(split_groups)
        self.update_split_map_attributes_from_groups()
        for primary, group in split_groups_association.items():
            if group == old_name:
                self.set_primaries_split_group([primary], new_name)


    @undoable
    def create_split_group(self, split_group_name: str, split_maps_list: list = []):
        """
        Create a new split group in the split_blendshape.
        Parameters:
            split_group_name (str): The name of the split group to create.
            split_maps_list (list): A list of split maps to add to the split group. Default is None.
        Returns:
            str: The name of the created split group.
        """
        # we need to add shape name as a place holder to understand where the split areas are going
        # the assumption is that all the split maps are suffixes
        if ENVIRONMENT.SHAPE_NAME_STR not in split_maps_list:
            split_maps_list = [ENVIRONMENT.SHAPE_NAME_STR] + split_maps_list

        split_groups = self.read_split_groups_attributes()
        # we need to create a target directory for the split group
        split_groups[split_group_name] = split_maps_list
        self.write_split_groups_attributes(split_groups)
        self.update_split_map_attributes_from_groups()
        return split_group_name

    @undoable
    def add_split_map_to_split_group(self, split_group_name: str, split_map_name: str):
        """
        Add a split map to a split group in the split_blendshape.
        Parameters:
            split_group_name (str): The name of the split group to add the split maps to.
            split_map_name (str): The name of the split map to add to the split group.
        Returns:
            None
        """
        if split_map_name not in self.get_split_maps():
            raise ValueError(f"Split map {split_map_name} does not exist")
        split_groups = self.read_split_groups_attributes()
        if split_group_name not in split_groups:
            raise ValueError(f"Split group {split_group_name} does not exist")
        # we need to add the split map to the split group
        existing_split_maps = split_groups[split_group_name]
        if split_map_name in existing_split_maps:
            raise ValueError(f"Split map {split_map_name} already exists in split group {split_group_name}")
        existing_split_maps.append(split_map_name)
        split_groups[split_group_name] = existing_split_maps
        self.write_split_groups_attributes(split_groups)
        self.update_split_map_attributes_from_groups()

    @undoable
    def remove_split_map_from_split_group(self, split_group_name: str, split_map_name: str):
        """
        Remove a split map from a split group in the split_blendshape.
        Parameters:
            split_group_name (str): The name of the split group to remove the split maps from.
            split_map_name (str): The name of the split map to remove from the split group.
        Returns:
            None
        """
        # if the split_map_name is the shape name we need to return.
        if split_map_name == ENVIRONMENT.SHAPE_NAME_STR:
            return
        if split_map_name not in self.get_split_maps():
            raise ValueError(f"Split map {split_map_name} does not exist")
        split_groups = self.read_split_groups_attributes()
        if split_group_name not in split_groups:
            raise ValueError(f"Split group {split_group_name} does not exist")
        # we need to remove the split maps from the split group
        existing_split_maps = split_groups[split_group_name]
        if split_map_name not in existing_split_maps:
            raise ValueError(f"Split map {split_map_name} does not exist in split group {split_group_name}")
        existing_split_maps.remove(split_map_name)
        split_groups[split_group_name] = existing_split_maps
        self.write_split_groups_attributes(split_groups)

    def remove_weight_from_split_map_edit_blendshape(self, split_map_name: str, weight_name: str):
        """
        Remove a target from a split map in the split_blendshape edit blendshape.
        Parameters:
            split_map_name (str): The name of the split map to remove the target from.
            weight_name (str): The name of the weight to remove from the split map.
        Returns:
            None
        """
        if self.get_current_edit_split_map() != split_map_name:
            return
        if self.split_map_edit_blendshape is None or not cmds.objExists(self.split_map_edit_blendshape):
            raise ValueError("Split map edit blendshape does not exist")
        edit_split_blend = Blendshape(self.split_map_edit_blendshape)
        weight_to_remove = edit_split_blend.get_weight_by_name(weight_name)
        if weight_to_remove is None:
            raise ValueError(f"Weight {weight_name} does not exist in edit blendshape")
        edit_split_blend.remove_target(weight_to_remove)

    @pause_shape_editor
    @undoable
    def remove_weight_from_split_map(self, split_map_name: str, weight_name: str):
        """
        Remove a target from a split map in the split_blendshape.
        Parameters:
            split_map_name (str): The name of the split map to remove the target from.
            weight_name (str): The name of the weight to remove from the split map.
        Returns:
            None
        """
        if split_map_name not in self.get_split_maps():
            raise ValueError(f"Split map {split_map_name} does not exist")
        split_weights = self.get_split_map_weights(split_map_name)
        weight_to_remove = None
        for weight in split_weights:
            if weight == weight_name:
                weight_to_remove = weight
                break
        if weight_to_remove is None:
            raise ValueError(f"Weight {weight_name} does not exist in split map {split_map_name}")
        # we need to remove the weight from the split map
        parent_dir = self.split_blendshape.get_weight_parent_directory(weight_to_remove)
        if parent_dir is None:
            raise ValueError(f"Weight {weight_name} does not have a parent directory")
        
        self.split_blendshape.remove_target(weight_to_remove)
        self.split_blendshape.remove_target_dir(parent_dir)

    @undoable
    def remove_split_group(self, split_group_name: str):
        """
        Remove a split group from the split_blendshape.
        Parameters:
            split_group_name (str): The name of the split group to remove.
        Returns:
            None
        """
        split_groups = self.read_split_groups_attributes()
        if split_group_name not in split_groups:
            raise ValueError(f"Split group {split_group_name} does not exist")
        # we need to remove the split group
        del split_groups[split_group_name]
        self.write_split_groups_attributes(split_groups)
        self.update_split_map_attributes_from_groups()

    def create_split_weight_head(self, split_data: SplitData) -> SplitWeightHead:
        """
        Create the split weight head: a duplicate of the base mesh with a
        blendshape holding one target per split weight of the split data.

        The weight map of each target is computed by compute_split_weight_values:
        linked split maps (same set of area endings) are averaged, the other
        split maps are multiplied. The NO_SPLIT_WEIGHT target has all its
        weights set to 1 and is used by the shapes that do not need any splitting.
        Parameters:
            split_data (SplitData): The split data holding the split weights.
        Returns:
            SplitWeightHead: The head mesh, its blendshape and the split weight targets.
        Example:
            >>> split_data = blue_steel.generate_split_data()
            >>> head = blue_steel.create_split_weight_head(split_data)
            >>> print(head.weights["side_L"])
        """
        base_name = self.base_mesh.split("|")[-1]
        head_mesh = self.duplicate_base_mesh_neutral_state(f"{base_name}_splitWeightHead")
        if cmds.listRelatives(head_mesh, parent=True):
            head_mesh = cmds.ls(cmds.parent(head_mesh, world=True)[0], long=True)[0]
        head_blendshape = Blendshape(cmds.blendShape(head_mesh, name=f"{base_name}_splitWeightHead_blendShape")[0])
        # reading every split map area weight map once
        split_map_areas = {}
        area_weights = {}
        for split_map in self.get_split_maps():
            split_map_weights = self.get_split_map_weights(split_map)
            split_map_areas[split_map] = [str(weight) for weight in split_map_weights]
            for weight in split_map_weights:
                area_weights[str(weight)] = weight
        area_values = {}
        for areas in split_data.split_weights.values():
            for area in areas:
                if area in area_values:
                    continue
                area_weight = area_weights.get(area)
                if area_weight is None:
                    raise ValueError(f"Split area '{area}' does not exist in the split maps.")
                area_values[area] = np.asarray(self.split_blendshape.get_weight_map_values(area_weight.id),
                                               dtype=float)
        vertex_count = head_blendshape.get_base_vertex_count()
        head_weights = {}
        for split_weight, areas in split_data.split_weights.items():
            values = compute_split_weight_values(areas,
                                                 split_map_areas,
                                                 area_values,
                                                 vertex_count=vertex_count)
            head_weight = head_blendshape.add_target(split_weight)
            head_blendshape.set_weight_map_values(head_weight.id, values.tolist())
            head_weights[split_weight] = head_weight
        return SplitWeightHead(mesh=head_mesh, blendshape=head_blendshape, weights=head_weights)

    def _validate_split_ready(self) -> None:
        """
        Raise a ValueError when the shapes can't be split: a split map is being
        edited or a split map is not normalized.
        """
        if self.get_current_edit_split_map() is not None:
            raise ValueError("Cannot split shapes while editing a split map. Please exit the edit mode first.")
        for split_map in self.get_split_maps():
            if not self.is_split_map_normalized(split_map):
                raise ValueError(f"Split map {split_map} is not normalized. Please normalize it before splitting shapes.")

    @undoable
    @pause_shape_editor
    def split_shapes(self, primary_list: list):
        """
        Split the given primaries, and all their related shapes, in place.
        The split primaries are removed once their split shapes are committed.
        Parameters:
            primary_list (list): A list of primary shapes to split.
        Returns:
            None
        """
        self._validate_split_ready()
        split_data = self.generate_split_data(primary_list)
        primaries_to_delete = [primary for primary in primary_list
                               if split_data.split_shapes.get(str(primary))]
        if not primaries_to_delete:
            raise ValueError("No shapes to split. Please make sure the primary shapes have a split group assigned.")
        self.split_and_commit_split_shapes(split_data, self)
        # we need to remove the primaries we just split
        self.remove_shapes(primaries_to_delete)

    @contextmanager
    def _split_session(self, split_data: SplitData) -> SplitSession:
        """
        Context manager handling the setup and teardown of a split bake.

        Creates the split weight head, turns the evaluation manager and cycle
        checks off for speed, and restores everything (deleting the head mesh)
        when the block exits, even on error.
        Parameters:
            split_data (SplitData): The split data used to create the head.
        Returns:
            SplitSession: The session holding the split bake state.
        Example:
            >>> with blue_steel._split_session(split_data) as session:
            ...     session.connect_shape("browUp", ["side_L"])
        """
        evaluation_mode = cmds.evaluationManager(query=True, mode=True)[0]
        head = None
        try:
            head = self.create_split_weight_head(split_data)
            cmds.evaluationManager(mode="off")
            cmds.cycleCheck(e=False)
            yield SplitSession(self, head)
        finally:
            cmds.evaluationManager(mode=evaluation_mode)
            cmds.cycleCheck(e=True)
            cmds.refresh(suspend=False)
            self.zero_out()
            if head is not None and cmds.objExists(head.mesh):
                cmds.delete(head.mesh)

    def split_and_commit_split_shapes(self,
                                      split_data: SplitData,
                                      destination_editor: BlueSteelEditor) -> None:
        """
        Split and commit the shapes of the split data to a destination editor.

        For every shape, each split shape is evaluated on the split weight head
        by activating its split weight, then committed to the destination
        editor. Shapes without split shapes are committed as they are (using
        the no split weight) when the destination is another editor, and
        skipped otherwise.
        Parameters:
            split_data (SplitData): The split data generated by generate_split_data.
            destination_editor (BlueSteelEditor): The destination editor instance.
        Returns:
            None
        Example:
            >>> split_data = blue_steel.generate_split_data(["browUp"])
            >>> blue_steel.split_and_commit_split_shapes(split_data, blue_steel)
        """
        self.zero_out()
        same_editor = self.name == destination_editor.name
        total_shapes = len(split_data.split_shapes)
        # --- Start the progress bar ---
        gMainProgressBar = mel.eval('$tmp = $gMainProgressBar')
        cmds.progressBar(gMainProgressBar, edit=True,
                         beginProgress=True,
                         isInterruptable=True,
                         status=f"Splitting 0/{total_shapes} shapes...",
                         maxValue=max(total_shapes, 1))
        try:
            with self._split_session(split_data) as session:
                for shape_name, split_shapes in split_data.split_shapes.items():
                    if cmds.progressBar(gMainProgressBar, query=True, isCancelled=True):
                        raise ShapeImportCancelled("Operation cancelled by user.")
                    cmds.progressBar(gMainProgressBar,
                                     edit=True,
                                     step=1,
                                     status=f"Splitting shape: {shape_name}...")
                    if not split_shapes and same_editor:
                        # nothing to split and the shape is already in the editor
                        continue
                    session.connect_shape(shape_name, split_data.get_shape_split_weights(shape_name))
                    if not split_shapes:
                        session.apply_split_weight(NO_SPLIT_WEIGHT)
                        session.commit_pose(shape_name, destination_editor)
                        continue
                    for split_shape in split_shapes:
                        session.apply_split_weight(split_data.get_split_weight(split_shape))
                        session.commit_pose(split_shape, destination_editor)
        except Exception as e:
            print(f"Error while splitting shapes: {e}")
            traceback.print_exc()
            raise e
        finally:
            cmds.progressBar(gMainProgressBar, edit=True, endProgress=True)
            destination_editor.zero_out()

    @pause_shape_editor
    @undoable
    def create_split_shapes_editor(self)-> str:
        """
        Create a new editor and add all the split shapes to it.
        Returns:
            str: The name of the new editor.
        """
        self._validate_split_ready()
        start_time = time.time()
        editor_name = f"{self.name.replace(f'_{ENVIRONMENT.EDITOR_NAME_SUFFIX}', '')}_split"
        count = ""
        while cmds.objExists(f"{editor_name}{count}"):
            if count == "":
                count = 1
            else:
                count += 1
        editor_name = f"{editor_name}{count}"

        split_data = self.generate_split_data()
        split_editor = self.create_new(editor_name=editor_name, mesh_name=self.base_mesh)
        self.split_and_commit_split_shapes(split_data, split_editor)

        elapsed_time = time.time() - start_time
        hours, remainder = divmod(elapsed_time, 3600)
        minutes, seconds = divmod(remainder, 60)
        print(f"Splitting shapes took: {int(hours):02d}:{int(minutes):02d}:{seconds:05.2f}")

        if split_editor:
            return split_editor.name

    def export_split_data(self, export_path: str):
        """
        Export the split data to a directory.
        Parameters:
            export_path (str): The path to export the split data to.
        Returns:
            None
        """
        self.export_split_settings(export_path)
        self.export_split_maps_weights(export_path)
        self.export_neutral_mesh_as_obj(export_path)

    @pause_shape_editor
    @undoable
    def import_split_data(self,
                          import_path: str,
                          transfer_method: WeightsTransferMethod|None = None,
                          import_settings: bool = True,
                          import_weights: bool = True):
        """
        Import the split data from a directory.
        Parameters:
            import_path (str): The path to import the split data from.
            transfer_method (WeightsTransferMethod | None): How to transfer
                the split map weights. ``None`` (the default) imports them by
                vertex ID and needs no ``neutral.obj``; a
                :class:`WeightsTransferMethod` member imports ``neutral.obj``
                and transfers the maps from it with that method.
            import_settings (bool): Import split groups and associations.
            import_weights (bool): Import maps; False imports only settings.
                Retained for the editor UI's existing keyword calls.
        Returns:
            None
        """
        # Preserve the former positional (path, import_weights, import_settings)
        # API as well as the new enum-based transfer method.
        if import_weights:
            if transfer_method is None:
                print("Transferring split maps weights by vertex ID")
                self.import_split_maps_weights(import_path)
            else:
                print(f"Transferring split maps weights using {transfer_method.value}")
                self.import_and_transfer_split_maps_weights(import_path,
                                                            transfer_method = transfer_method,)

        if import_settings:
            self.import_split_settings(import_path)
            self._ensure_split_shape_name_item_in_groups()

    def get_primaries_split_groups_association(self):
        """
        Creates a dictionary with all the primaries and their associated split groups.
        """
        split_map_associations = dict()
        for primary in self.get_primary_shapes():
            group = self.get_primary_split_group(primary)
            split_map_associations[primary] = group
        return split_map_associations

    def generate_split_data(self, primaries_list: list = None) -> SplitData:
        """
        Generate the split data of the shapes to split.

        When a list of primaries is given, the primaries and all their related
        inbetweens, combos and combo inbetweens are processed, and only the
        listed primaries are split (the other primaries are treated as NoSplit).
        Parameters:
            primaries_list (list): The primaries to split. When None all the
                shapes of the editor are processed.
        Returns:
            SplitData: The split shapes, their split areas and the split weights.
        Example:
            >>> split_data = blue_steel.generate_split_data(["browUp"])
            >>> print(split_data.split_shapes["browUp"])
            ['browUpL', 'browUpR']
        """
        self.sync_network()
        primary_split_groups = self.get_primaries_split_groups_association()
        if primaries_list is None:
            shape_names = list(self.blendshape.get_weights())
        else:
            primaries_list = [str(primary) for primary in primaries_list]
            primary_split_groups = {
                primary: group if primary in primaries_list else NO_SPLIT_GROUP
                for primary, group in primary_split_groups.items()
            }
            shape_names = set()
            for primary in primaries_list:
                if self.network.get_shape(primary) is None:
                    print(f"Warning: Primary '{primary}' not found in the network. Skipping split.")
                    continue
                shape_names.add(primary)
                shape_names.update(str(shape) for shape in self.network.get_related_shapes_downstream(primary))
        shapes = []
        for shape_name in utilities.sort_for_insertion(list(shape_names), self.separator):
            shape = self.network.get_shape(shape_name)
            if shape is None:
                print(f"Warning: Shape '{shape_name}' not found in the network. Skipping split.")
                continue
            shapes.append(shape)
        split_map_areas = {
            split_map: [str(weight) for weight in self.get_split_map_weights(split_map)]
            for split_map in self.get_split_maps()
        }
        return build_split_data(shapes=shapes,
                                primary_split_groups=primary_split_groups,
                                split_groups=self.read_split_groups_attributes(),
                                split_map_areas=split_map_areas,
                                separator=self.separator,
                                shape_name_area=ENVIRONMENT.SHAPE_NAME_STR)
    
    @pause_shape_editor
    @undoable
    def export_split_settings(self, export_path: str):
        """
        Export the split settings to a directory.
        Parameters:
            export_path (str): The path to export the split settings to.
        Returns:
            None
        """
        if not os.path.exists(export_path):
            os.makedirs(export_path)
        split_groups = self.read_split_groups_attributes()
        # we need to get the split group associations for each primary shape
        split_map_associations = self.get_primaries_split_groups_association()
        split_settings = {
            "split_groups": split_groups,
            "split_map_associations": split_map_associations
        }
        # we need to write the split settings to a json file
        export_file = os.path.join(export_path, "split_settings.json")
        with open(export_file, "w") as f:
            json.dump(split_settings, f, indent=4)

    def switch_visibility_to_split_map_edit_mesh(self, state):
        """
        Switch the visibility of the split map edit mesh.
        Parameters:
            state (bool): The state to switch the visibility to. Default is True.
        Returns:
            None
        """
        if self.split_map_edit_mesh is None or not cmds.objExists(self.split_map_edit_mesh):
            cmds.setAttr(f"{self.base_mesh}.visibility", True)
            return
        # we need to check if we are in a sculpt or weight painting mode and switch to object mode if we are
        current_context = cmds.currentCtx()
        if current_context in ["sculptMeshCacheContext", "artAttrBlendShapeContext"]:
            cmds.setToolTo("selectSuperContext")
        cmds.setAttr(f"{self.split_map_edit_mesh}.visibility", state)
        cmds.setAttr(f"{self.base_mesh}.visibility", not state)


    def create_split_map_edit_mesh(self):
        """
        Create a duplicate of the mesh with a blendshape for each split map.
        The input mesh for each target is the base mesh.
        """
        # check if the attribute exists.
        split_mesh_attr = ENVIRONMENT.SPLIT_MAP_EDIT_MESH_ATTR_STRING_IDENTIFIER
        attrUtils.add_message_attr(self.name, split_mesh_attr)
        split_map_edit_mesh_name = f"{self.base_mesh.split('|')[-1]}_{split_mesh_attr}"
        split_map_edit_mesh = self.duplicate_base_mesh_neutral_state(split_map_edit_mesh_name)
        mayaUtils.assign_default_material(split_map_edit_mesh)
        # let's connect the split map edit mesh to the attribute
        cmds.connectAttr(f"{split_map_edit_mesh}.message",f"{self.name}.{split_mesh_attr}", force=True)
         #we need to add all the split maps
        self.switch_visibility_to_split_map_edit_mesh(True)
        return split_map_edit_mesh

    def get_current_edit_split_map(self):
        """
        Get the current split map edit mesh.
        Returns:
            str: The name of the current split map edit mesh.
        """
        if self.split_map_edit_blendshape is None or not cmds.objExists(self.split_map_edit_blendshape):
            #print("Split map edit blendshape does not exist")
            return None
        string_attr = ENVIRONMENT.SPLIT_MAP_EDIT_CURRENT_ATTR_STRING_IDENTIFIER
        if not cmds.attributeQuery(string_attr, node=self.split_map_edit_blendshape, exists=True):
            #print("Split map edit current attribute does not exist")
            return None
        attr_name = f"{self.split_map_edit_blendshape}.{string_attr}"
        attr = cmds.getAttr(attr_name) or None
        return attr
    
    def cancel_current_edit_split_map(self):
        """
        Cancel the current split map edit mesh.
        This will delete the split map edit mesh and switch the visibility back to the base mesh.
        """
        if self.split_map_edit_mesh is None or not cmds.objExists(self.split_map_edit_mesh):
            raise ValueError("Split map edit mesh does not exist")
        self.switch_visibility_to_split_map_edit_mesh(False)
        cmds.delete(self.split_map_edit_mesh)

    def sync_split_map_weights_to_split_map_edit_weights(self):
        """
        Sync the weights from the split_blendshape to the split_map_edit_blendshape.
        This will transfer the weight maps from the split_blendshape to the split_map_edit_blendshape.
        """
        current_edit_split_map = self.get_current_edit_split_map()
        if current_edit_split_map is None:
            raise ValueError("No current split map edit mesh found")
        if self.split_map_edit_blendshape is None or not cmds.objExists(self.split_map_edit_blendshape):
            raise ValueError("Split map edit blendshape does not exist")
        edit_split_blend = Blendshape(self.split_map_edit_blendshape)
        # we need to clear up all the weights in the split_blendshape weight map.
        weights_to_delete = self.get_split_map_weights(current_edit_split_map)
        for weight in weights_to_delete:
            self.remove_weight_from_split_map(current_edit_split_map, weight)
        for edit_weight in edit_split_blend.get_weights():
            print(f"Syncing weight {edit_weight} to split map {current_edit_split_map}")
            area = edit_weight.split(f"{current_edit_split_map}_")[-1]
            self.add_weight_to_split_map(current_edit_split_map, area)
            split_weight = self.split_blendshape.get_weight_by_name(edit_weight)
            if split_weight is None:
                raise ValueError(f"Weight {area} does not exist in split map edit blendshape")
            print(f"Transferring weight map from {edit_weight} to {split_weight}")
            edit_split_blend.transfer_weight_map(source_weight_id=edit_weight.id,
                                                 target_weight_id=split_weight.id,
                                                 target_blendshape=self.split_blendshape.name)

    def apply_current_edit_split_map(self):
        """
        Apply the current split map edit mesh to the split_blendshape.
        This will transfer the weight maps from the split map edit mesh to the split_blendshape.
        """
        self.sync_split_map_weights_to_split_map_edit_weights()
        self.switch_visibility_to_split_map_edit_mesh(False)
        cmds.delete(self.split_map_edit_mesh)

    def activate_edit_split_weight(self, weight_name: str):
        current_edit_split_map = self.get_current_edit_split_map()
        if current_edit_split_map is None:
            raise ValueError("No current split map edit mesh found")
        if self.split_map_edit_blendshape is None or not cmds.objExists(self.split_map_edit_blendshape):
            raise ValueError("Split map edit blendshape does not exist")
        edit_split_blend = Blendshape(self.split_map_edit_blendshape)
        weight = edit_split_blend.get_weight_by_name(weight_name)
        if weight is None:
            raise ValueError(f"Weight {weight_name} does not exist in split map edit blendshape")
        for w in edit_split_blend.get_weights():
            edit_split_blend.set_weight_value(w, 1.0 if w == weight else 0.0)

    def set_current_edit_split_map_weight_paint_mask(self, weight_name: str):
        current_edit_split_map = self.get_current_edit_split_map()
        if current_edit_split_map is None:
            raise ValueError("No current split map edit mesh found")
        if self.split_map_edit_blendshape is None or not cmds.objExists(self.split_map_edit_blendshape):
            raise ValueError("Split map edit blendshape does not exist")
        edit_split_blend = Blendshape(self.split_map_edit_blendshape)
        weight = edit_split_blend.get_weight_by_name(weight_name)
        if weight is None:
            raise ValueError(f"Weight {weight_name} does not exist in split map edit blendshape")
        edit_split_blend.set_target_mask_paint_mode(weight.id)

    def set_current_edit_split_map_weight_paint_weight(self, weight_name: str):
        if self.get_current_edit_split_map() is None:
            raise ValueError("No current split map edit mesh found")
        if self.split_map_edit_blendshape is None or not cmds.objExists(self.split_map_edit_blendshape):
            raise ValueError("Split map edit blendshape does not exist")
        edit_split_blend = Blendshape(self.split_map_edit_blendshape)
        weight = edit_split_blend.get_weight_by_name(weight_name)
        if weight is None:
            raise ValueError(f"Weight {weight_name} does not exist in split map edit blendshape")
        edit_split_blend.set_target_weight_paint_mode(weight)

    def set_current_edit_split_map_weight_active(self, weight_name: str):
        if self.get_current_edit_split_map() is None:
            raise ValueError("No current split map edit mesh found")
        if self.split_map_edit_blendshape is None or not cmds.objExists(self.split_map_edit_blendshape):
            raise ValueError("Split map edit blendshape does not exist")

        edit_split_blend = Blendshape(self.split_map_edit_blendshape)
        selected_weight = edit_split_blend.get_weight_by_name(weight_name)
        if selected_weight is None:
            raise ValueError(f"Weight {weight_name} does not exist in split map edit blendshape")
        for weight in edit_split_blend.get_weights():
            edit_split_blend.set_weight_value(weight, 1.0 if weight == selected_weight else 0.0)

    def get_current_edit_split_map_weight_values(self) -> dict:
        if self.get_current_edit_split_map() is None:
            return {}
        if self.split_map_edit_blendshape is None or not cmds.objExists(self.split_map_edit_blendshape):
            return {}

        edit_split_blend = Blendshape(self.split_map_edit_blendshape)
        return {
            str(weight): float(edit_split_blend.get_weight_value(weight))
            for weight in edit_split_blend.get_weights()
        }

    def set_current_edit_split_map_weight_value(self, weight_name: str, value: float):
        if self.get_current_edit_split_map() is None:
            raise ValueError("No current split map edit mesh found")
        if self.split_map_edit_blendshape is None or not cmds.objExists(self.split_map_edit_blendshape):
            raise ValueError("Split map edit blendshape does not exist")

        edit_split_blend = Blendshape(self.split_map_edit_blendshape)
        weight = edit_split_blend.get_weight_by_name(weight_name)
        if weight is None:
            raise ValueError(f"Weight {weight_name} does not exist in split map edit blendshape")
        edit_split_blend.set_weight_value(weight, max(0.0, min(1.0, float(value))))

    def create_split_map_edit_blendshape(self, split_map_name: str):
        """
        Create a blendshape node for the split map edit mesh. This is useful when importing split maps from another file.
        """
        current_edit_split_map = self.get_current_edit_split_map()
        if current_edit_split_map is not None and current_edit_split_map != split_map_name:
            # we need to create a prompt to ask the user if they want to switch to the new split map edit mesh
            result = cmds.confirmDialog(title='Switch Split Map Edit Mesh',
                                        message=f'You are currently editing the split map "{current_edit_split_map}".\nDo you want to apply the edits to the split map before switching to "{split_map_name}"?',
                                        button=['Yes', 'No', 'Cancel'],
                                        defaultButton='Yes',
                                        cancelButton='Cancel',
                                        dismissString='Cancel')
            if result == 'Yes':
                self.apply_current_edit_split_map()
            elif result == 'Cancel':
                return
        if current_edit_split_map == split_map_name:
            raise ValueError(f"Split map {split_map_name} is already being edited")
        if split_map_name not in self.get_split_maps():
            raise ValueError(f"Split map {split_map_name} does not exist")
        if self.split_map_edit_mesh is None or not cmds.objExists(self.split_map_edit_mesh):
            self.create_split_map_edit_mesh()
        # we need to clear any existing blendshape nodes from the split map edit mesh
        if self.split_map_edit_blendshape is not None and cmds.objExists(self.split_map_edit_blendshape):
            cmds.delete(self.split_map_edit_blendshape)
        # let's create a blendshape node for the split map edit mesh
        split_map_edit_blendshape_name = f"{self.split_map_edit_mesh.split('|')[-1]}_blendShape"
        split_map_edit_blendshape = cmds.blendShape(self.split_map_edit_mesh,
                                                    name=split_map_edit_blendshape_name)[0]
        # let's connect the split map edit blendshape to the attribute
        split_map_edit_blend_attr = ENVIRONMENT.SPLIT_MAP_EDIT_BLENDSHAPE_ATTR_STRING_IDENTIFIER
        attrUtils.add_message_attr(self.name, split_map_edit_blend_attr)
        cmds.connectAttr(f"{split_map_edit_blendshape}.message",f"{self.name}.{split_map_edit_blend_attr}",
                         force=True)
        split_map_edit_blendshape = Blendshape(split_map_edit_blendshape)
        # we need to add a string attribute where to store the current split map.
        split_map_edit_current_attr = ENVIRONMENT.SPLIT_MAP_EDIT_CURRENT_ATTR_STRING_IDENTIFIER
        attrUtils.add_string_attr(split_map_edit_blendshape, split_map_edit_current_attr, split_map_name)
        for weight in self.get_split_map_weights(split_map_name):
            new_target_weight = split_map_edit_blendshape.add_target(weight)
            # we need to transfer the weight maps from the split weight to the newly created weight.
            self.split_blendshape.transfer_weight_map(source_weight_id = weight.id,
                                                      target_weight_id = new_target_weight.id,
                                                      target_blendshape = split_map_edit_blendshape.name,)
            split_map_edit_blendshape.connect_mesh_to_target(new_target_weight.id, self.base_mesh)
            split_map_edit_blendshape.set_weight_value(new_target_weight, 1.0)

    def import_split_settings(self, import_path: str):
        """
        Import the split settings from a directory.
        Parameters:
            import_path (str): The path to import the split settings from.
        Returns:
            None
        """
        valid_split_maps = self.get_split_maps()
        import_file = os.path.join(import_path, "split_settings.json")
        if os.path.exists(import_file):
            with open(import_file, "r") as f:
                split_settings = json.load(f)
            split_groups = split_settings.get("split_groups", {})
            for group, split_maps in split_groups.items():
                split_groups[group] = [split_map for split_map in split_maps if split_map in valid_split_maps]
            # legacy files may contain a "split_maps_order" key: it is ignored
            split_map_associations = split_settings.get("split_map_associations", {})
            self.write_split_groups_attributes(split_groups)
            self.update_split_map_attributes_from_groups()
            primary_shapes = self.get_primary_shapes()
            for primary, group in split_map_associations.items():
                if primary not in primary_shapes:
                    #print(f"Primary shape {primary} does not exist in the blendshape. Skipping association.")
                    continue
                self.set_primaries_split_group([primary], group)
            # we need to check if the split maps in the split_groups are valid. If not, we need to remove them from the split_groups.

    def import_neutral_mesh_from_obj(self, import_path: str, namespace: str = None):
        """
        Import the neutral mesh from an OBJ file.
        Parameters:
            import_path (str): The path to import the neutral mesh from.
            namespace (str | None): Optional namespace for temporary ownership.
        Returns:
            list[str] | None: Imported nodes, or None if the OBJ is missing.
        """
        import_file = os.path.join(import_path, "neutral.obj")
        if os.path.exists(import_file):
            options = (
                {"namespace": namespace, "mergeNamespacesOnClash": True}
                if namespace else {}
            )
            imported_nodes = cmds.file(import_file,
                                       i=True,
                                       type="OBJ",
                                       options="mo=1",
                                       ignoreVersion=True,
                                       returnNewNodes=True,
                                       **options)
            return imported_nodes
        return None


    def export_neutral_mesh_as_obj(self, export_path: str):
        """
        Export the neutral mesh as an OBJ file.
        Parameters:
            export_path (str): The path to export the neutral mesh to.
        Returns:
            None
        """
        if not os.path.exists(export_path):
            os.makedirs(export_path)
        export_file = os.path.join(export_path, "neutral.obj")
        neutral = self.duplicate_base_mesh_neutral_state("neutral")
        cmds.select(neutral)
        cmds.file(export_file,
                  force=True,
                  options="groups=0;ptgroups=0;materials=0;smoothing=0;normals=0",
                  type="OBJexport",
                  exportSelected=True)
        cmds.delete(neutral)


    @undoable
    def import_and_transfer_split_maps_weights(self,
                                               import_path: str,
                                               transfer_method: WeightsTransferMethod = WeightsTransferMethod.UVS):
        """
        Import the split maps from a directory and transfer their weights.
        Parameters:
            import_path (str): The path to import the split maps from.
            uv_set (str | None): The UV set to use for transferring the weights.
            transfer_method (WeightsTransferMethod): The method to use for transferring the weights.
        Returns:
            None
        """
        for filename in ("neutral.obj", "split_maps_weights.json"):
            if not os.path.isfile(os.path.join(import_path, filename)):
                raise FileNotFoundError(f"{filename} not found in {import_path}")

        # Everything created during import belongs to this namespace, including
        # partial editor construction if create_new raises. Never reuse or
        # delete an existing user's temp_editor or an arbitrary imported node.
        namespace = "bsSplitMapImport"
        suffix = 1
        while cmds.namespace(exists=f":{namespace}"):
            namespace = f"bsSplitMapImport{suffix}"
            suffix += 1
        namespace = f":{namespace}"
        selection = cmds.ls(selection=True, long=True) or []
        cmds.namespace(add=namespace)
        editor_name = f"{namespace}:temp_editor"
        directory_name = f"{editor_name}_Blendshapes_GRP"
        try:
            imported_nodes = self.import_neutral_mesh_from_obj(import_path, namespace)
            mesh_shapes = [
                node for node in imported_nodes or []
                if cmds.nodeType(node) == "mesh"
                and not cmds.getAttr(f"{node}.intermediateObject")
            ]
            if len(mesh_shapes) != 1:
                raise ValueError(
                    f"neutral.obj must contain exactly one mesh; found {len(mesh_shapes)}."
                )
            imported_mesh = cmds.listRelatives(
                mesh_shapes[0], parent=True, fullPath=True,
            )[0]
            temp_editor = BlueSteelEditor.create_new(
                editor_name, imported_mesh, self.separator,
            )
            # Fail on incompatible source data instead of transferring default
            # maps left behind by a skipped vertex-count mismatch.
            temp_editor.import_split_maps_weights(import_path, strict=True)
            print(f"Using transfer method: {transfer_method}")
            transfer_blendshape_weight_maps(
                source_mesh=imported_mesh,
                destination_mesh=self.base_mesh,
                transfer_method=transfer_method,
                source_blendshape=temp_editor.split_blendshape.name,
                destination_blendshape=self.split_blendshape.name,
                organize_target_directories=True,
                
            )
        finally:
            # Shape Editor folders live on a shared node, outside the namespace.
            # Remove only our folder, also when editor construction failed.
            try:
                directories = cmds.getAttr(
                    "shapeEditorManager.blendShapeDirectory", multiIndices=True,
                ) or []
                for index in directories:
                    if cmds.getAttr(
                        f"shapeEditorManager.blendShapeDirectory[{index}].directoryName"
                    ) == directory_name:
                        self.remove_shape_editor_directory(index)
            except Exception as exc:
                cmds.warning(f"Could not remove temporary Shape Editor folder: {exc}")
            try:
                if cmds.namespace(exists=namespace):
                    cmds.namespace(removeNamespace=namespace, deleteNamespaceContent=True)
            except Exception as exc:
                cmds.warning(f"Could not remove temporary namespace '{namespace}': {exc}")
            try:
                if selection:
                    cmds.select(selection, replace=True)
                else:
                    cmds.select(clear=True)
            except RuntimeError as exc:
                cmds.warning(f"Could not restore selection after split-map import: {exc}")


    def export_split_maps_weights(self, export_path: str):
        """
        Export the split maps to a directory.
        Parameters:
            export_path (str): The path to export the split maps to.
        Returns:
            None
        """
        if not os.path.exists(export_path):
            os.makedirs(export_path)
        split_maps_weights = {}
        for split_map in self.get_split_maps():
            split_map_weights = self.get_split_map_weights(split_map)
            split_map_data = {}
            for weight in split_map_weights:
                weight_map_values = self.split_blendshape.get_weight_map_values(weight.id)
                split_map_data[weight] = weight_map_values
            split_maps_weights[split_map] = split_map_data
        # we need to write the split maps weights to a json file
        export_file = os.path.join(export_path, "split_maps_weights.json")
        with open(export_file, "w") as f:
            json.dump(split_maps_weights, f, indent=4)

    def import_split_maps_weights(self, import_path: str, strict: bool = False):
        """
        Import the split maps from a directory.
        Parameters:
            import_path (str): The path to import the split maps from.
            strict (bool): Reject missing files and incompatible weight arrays
                before creating maps. Used for the temporary UV-transfer source.
        Returns:
            None
        """
        import_file = os.path.join(import_path, "split_maps_weights.json")
        base_mesh_vertex_count = cmds.polyEvaluate(self.base_mesh, vertex=True)
        if strict and not os.path.isfile(import_file):
            raise FileNotFoundError(f"Split map weights not found: {import_file}")
        if os.path.exists(import_file):
            with open(import_file, "r") as f:
                split_maps_weights = json.load(f)
            if strict:
                for split_map, split_map_data in split_maps_weights.items():
                    for weight, values in split_map_data.items():
                        if not weight.startswith(f"{split_map}_") or weight == f"{split_map}_":
                            raise ValueError(f"Invalid target name '{weight}' for split map '{split_map}'.")
                        if not isinstance(values, list) or len(values) != base_mesh_vertex_count:
                            raise ValueError(
                                f"Weight map '{weight}' must have {base_mesh_vertex_count} "
                                "values to match neutral.obj."
                            )
            self.clear_all_split_maps()
            for split_map, split_map_data in split_maps_weights.items():
                split_map_areas = [x[len(split_map) + 1:] for x in split_map_data.keys()]
                self.create_split_map(split_map, split_map_areas)
                for weight, weight_map_values in split_map_data.items():
                    weight = self.split_blendshape.get_weight_by_name(weight)
                    if weight is None:
                        raise ValueError(f"Weight {weight} does not exist in the split_blendshape")
                    # we need to check if the length of the weight_map_values matches the base_mesh_vertex_count
                    if len(weight_map_values) != base_mesh_vertex_count:
                        print(f"Warning: Weight map values for weight {weight} in split map {split_map} does not match the base mesh vertex count. Skipping this weight.")
                        continue
                    self.split_blendshape.set_weight_map_values(weight.id, weight_map_values)

    def clear_all_split_maps(self):
        """
        Clear all the split maps in the split_blendshape.
        Returns:
            None
        """
        for split_map in self.get_split_maps():
            self.delete_split_map(split_map)

    def copy_edit_split_weight_map_values(self, shape_name: str):
        """
        Copy a weight from the split_blendshape to the split_maps_blendshape.
        Parameters:
            shape_name (str): The name of the shape to copy the weight map from."""
        split_map_edit_blendshape = self.split_map_edit_blendshape
        if not split_map_edit_blendshape or not cmds.objExists(split_map_edit_blendshape):
            raise ValueError("Split map edit blendshape does not exist")
        split_map_edit_blendshape = Blendshape(split_map_edit_blendshape)
        self.copy_blendshape_weight_map_values(split_map_edit_blendshape,
                                               shape_name)

    def copy_split_weight_map_values(self, shape_name: str):
        """Copy a weight map from the source split blendshape."""
        self.copy_blendshape_weight_map_values(self.split_blendshape, shape_name)

    def paste_edit_split_weight_map_values(self, shape_name: str):
        """
        Paste a weight from the split_blendshape to the split_maps_blendshape.
        Parameters:
            shape_name (str): The name of the shape to paste the weight map to."""
        split_map_edit_blendshape = self.split_map_edit_blendshape
        if not split_map_edit_blendshape or not cmds.objExists(split_map_edit_blendshape):
            raise ValueError("Split map edit blendshape does not exist")
        split_map_edit_blendshape = Blendshape(split_map_edit_blendshape)
        self.paste_blendshape_weight_map_values_to_shape(split_map_edit_blendshape, shape_name)

    def paste_inverted_edit_split_weight_map_values(self, shape_name: str):
        """
        Paste an inverted weight from the split_blendshape to the split_maps_blendshape.
        Parameters:
            shape_name (str): The name of the shape to paste the weight map to."""
        split_map_edit_blendshape = self.split_map_edit_blendshape
        if not split_map_edit_blendshape or not cmds.objExists(split_map_edit_blendshape):
            raise ValueError("Split map edit blendshape does not exist")
        split_map_edit_blendshape = Blendshape(split_map_edit_blendshape)
        self.paste_blendshape_weight_map_values_to_shape(split_map_edit_blendshape, shape_name, invert=True)

    def paste_multiplied_edit_split_weight_map_values(self, shape_name: str):
        """
        Paste a multiplied weight from the split_blendshape to the split_maps_blendshape.
        Parameters:
            shape_name (str): The name of the shape to paste the weight map to."""
        split_map_edit_blendshape = self.split_map_edit_blendshape
        if not split_map_edit_blendshape or not cmds.objExists(split_map_edit_blendshape):
            raise ValueError("Split map edit blendshape does not exist")
        split_map_edit_blendshape = Blendshape(split_map_edit_blendshape)
        self.paste_blendshape_weight_map_values_to_shape(split_map_edit_blendshape, shape_name, multiply=True)

    def add_edit_split_weight_map_values(self, shape_name: str):
        """
        Add a weight from the split_blendshape to the split_maps_blendshape.
        Parameters:
            shape_name (str): The name of the shape to add the weight map to."""
        split_map_edit_blendshape = self.split_map_edit_blendshape
        if not split_map_edit_blendshape or not cmds.objExists(split_map_edit_blendshape):
            raise ValueError("Split map edit blendshape does not exist")
        split_map_edit_blendshape = Blendshape(split_map_edit_blendshape)
        self.paste_blendshape_weight_map_values_to_shape(split_map_edit_blendshape, shape_name, add=True)

    def subtract_edit_split_weight_map_values(self, shape_name: str):
        """
        Subtract a weight from the split_blendshape to the split_maps_blendshape.
        Parameters:
            shape_name (str): The name of the shape to subtract the weight map from."""
        split_map_edit_blendshape = self.split_map_edit_blendshape
        if not split_map_edit_blendshape or not cmds.objExists(split_map_edit_blendshape):
            raise ValueError("Split map edit blendshape does not exist")
        split_map_edit_blendshape = Blendshape(split_map_edit_blendshape)
        self.paste_blendshape_weight_map_values_to_shape(split_map_edit_blendshape, shape_name, subtract=True)

    def convert_soft_selection_to_edit_split_weight_map(self, shape_name: str):
        split_map_edit_blendshape = self.split_map_edit_blendshape
        if not split_map_edit_blendshape or not cmds.objExists(split_map_edit_blendshape):
            raise ValueError("Split map edit blendshape does not exist")
        split_map_edit_blendshape = Blendshape(split_map_edit_blendshape)
        self.convert_soft_selection_to_weight_map(split_map_edit_blendshape, shape_name)

    def _mirror_shape_weight_map_values(self,
                                        blendshape: Blendshape,
                                        shape_name: str,
                                        action,
                                        mirror_axis,
                                        mirror_direction,
                                        mirror_blend_falloff: float,
                                        tolerance: float,
                                        mapping,
                                        symmetry_edge) -> np.ndarray:
        """Mirror or flip the weight map of one shape through ``mayaUtils``.

        The base mesh of ``blendshape`` is used as the mesh whose vertex order
        defines the weight map, so callers only have to name the shape.

        Parameters:
            blendshape (Blendshape): Blendshape node owning the weight map.
            shape_name (str): Weight alias of the shape to mirror.
            action: ``MirrorAction`` member or its string value.
            mirror_axis: ``MirrorAxis`` member or its string value.
            mirror_direction: ``MirrorDirection`` member or its string value.
            mirror_blend_falloff (float): Falloff band width, ``None`` for the
                :data:`mayaUtils.DEFAULT_MIRROR_BLEND_FALLOFF` default.
            tolerance (float): Geometric match tolerance in object units.
            mapping: ``MirrorMapping`` member or its string value.
            symmetry_edge: Seed edge of the topological mapping.
        Returns:
            numpy.ndarray: The weight map written for ``shape_name``, or
            ``None`` when the mirror was cancelled from the progress bar.

        Raises:
            ValueError: If the blendshape, the shape or its base mesh is
                missing, or if ``mayaUtils.mirror_blendshape_weight_map``
                rejects the arguments.
        """
        if blendshape is None or not cmds.objExists(blendshape.name):
            raise ValueError("Cannot mirror a weight map without a "
                             "blendshape node.")
        weight = blendshape.get_weight_by_name(shape_name)
        if weight is None:
            raise ValueError(f"Shape '{shape_name}' not found in {blendshape.name}.")
        base_meshes = blendshape.get_base() or []
        if not base_meshes:
            raise ValueError(f"Blendshape '{blendshape.name}' has no base mesh "
                             f"whose vertex order could define the weight map.")

        mirrored_maps = mayaUtils.mirror_blendshape_weight_map(
            mesh_name=base_meshes[0],
            blendshape_name=blendshape.name,
            weight_id=weight.id,
            action=action,
            mirror_axis=mirror_axis,
            mirror_direction=mirror_direction,
            mirror_blend_falloff=mirror_blend_falloff,
            tolerance=tolerance,
            mapping=mapping,
            symmetry_edge=symmetry_edge,
            sampler=sample_mirrored_weight_maps)
        return mirrored_maps.get(weight.id)

    def mirror_split_weight_map_values(self,
                                       shape_name: str,
                                       action=mayaUtils.MirrorAction.MIRROR,
                                       mirror_axis=mayaUtils.MirrorAxis.X,
                                       mirror_direction=mayaUtils.MirrorDirection.LEFT_TO_RIGHT,
                                       mirror_blend_falloff: float = None,
                                       tolerance: float = mayaUtils.DEFAULT_MIRROR_TOLERANCE,
                                       mapping=mayaUtils.MirrorMapping.SURFACE,
                                       symmetry_edge=None) -> np.ndarray:
        """Mirror or flip the weight map of a split shape on the base mesh.

        The split shapes live on the split blendshape (one shape per split map
        area) and their weight maps are painted in object space, so they can be
        mirrored across an axis like any other weight map. The base mesh of the
        split blendshape is used as the mesh whose vertex order defines the
        map, which means ``shape_name`` is the only required argument.

        Parameters:
            shape_name (str): Weight alias of the split shape to mirror, e.g.
                ``"mouth_left"`` for split map ``mouth`` and area ``left``.
            action (MirrorAction | str): ``MirrorAction.MIRROR`` (default)
                copies the source side onto the other one,
                ``MirrorAction.FLIP`` swaps both sides.
            mirror_axis (MirrorAxis | str): Object-space axis of the mirror,
                ``MirrorAxis.X`` (default), ``"y"`` or ``"z"``.
            mirror_direction (MirrorDirection | str): Side the values are
                copied from. ``LEFT_TO_RIGHT`` (default) keeps the negative
                side of the axis, ``RIGHT_TO_LEFT`` the positive one.
            mirror_blend_falloff (float, optional): Width of the transition
                band as a fraction of the bounding box along the axis, clamped
                to ``0..1``. Defaults to
                :data:`mayaUtils.DEFAULT_MIRROR_BLEND_FALLOFF` (``0.2``).
            tolerance (float, optional): Maximum distance between a vertex and
                the reflected position of its counterpart, in object units.
                Defaults to :data:`mayaUtils.DEFAULT_MIRROR_TOLERANCE`
                (``0.001``); only used by ``MirrorMapping.GEOMETRIC``.
            mapping (MirrorMapping | str): Source of the vertex pairing,
                ``MirrorMapping.SURFACE`` (default, samples the
                mirrored position through a temporary skinCluster
                transfer: fast and interpolated),
                ``MirrorMapping.GEOMETRIC`` (exact vertex pairing
                within ``tolerance``) or ``MirrorMapping.TOPOLOGICAL``.
            symmetry_edge (None | int | str | tuple | list): Edge lying on the
                symmetry line, required by ``MirrorMapping.TOPOLOGICAL``.
                ``None`` falls back to the first selected edge.

        Returns:
            numpy.ndarray: The mirrored weight map of ``shape_name``.

        Raises:
            ValueError: If there is no split blendshape, if ``shape_name`` is
                not a weight of it, or if the mirror arguments are invalid.

        Example:
            >>> blue_steel = BlueSteelEditor("myRig")
            >>> values = blue_steel.mirror_split_weight_map_values(
            ...     "mouth_left", action="flip", mirror_axis="x")
        """
        return self._mirror_shape_weight_map_values(self.split_blendshape,
                                                   shape_name,
                                                   action=action,
                                                   mirror_axis=mirror_axis,
                                                   mirror_direction=mirror_direction,
                                                   mirror_blend_falloff=mirror_blend_falloff,
                                                   tolerance=tolerance,
                                                   mapping=mapping,
                                                   symmetry_edge=symmetry_edge)

    def mirror_edit_split_weight_map_values(self,
                                            shape_name: str,
                                            action=mayaUtils.MirrorAction.MIRROR,
                                            mirror_axis=mayaUtils.MirrorAxis.X,
                                            mirror_direction=mayaUtils.MirrorDirection.LEFT_TO_RIGHT,
                                            mirror_blend_falloff: float = None,
                                            tolerance: float = mayaUtils.DEFAULT_MIRROR_TOLERANCE,
                                            mapping=mayaUtils.MirrorMapping.SURFACE,
                                            symmetry_edge=None) -> np.ndarray:
        """Mirror or flip the weight map of a shape in the split map edit node.

        This is the edit mode twin of
        :meth:`mirror_split_weight_map_values`: it works on the temporary split
        map edit blendshape the split map edit mesh is painted on, so a split
        map can be mirrored before :meth:`apply_current_edit_split_map` copies
        it back onto the split blendshape.

        Parameters:
            shape_name (str): Weight alias of the area to mirror in the split
                map edit blendshape.
            action (MirrorAction | str): ``MirrorAction.MIRROR`` (default) or
                ``MirrorAction.FLIP``.
            mirror_axis (MirrorAxis | str): Object-space axis of the mirror,
                ``MirrorAxis.X`` (default), ``"y"`` or ``"z"``.
            mirror_direction (MirrorDirection | str): Side the values are
                copied from, ``LEFT_TO_RIGHT`` (default) or
                ``RIGHT_TO_LEFT``.
            mirror_blend_falloff (float, optional): Width of the transition
                band as a fraction of the bounding box along the axis, clamped
                to ``0..1``. Defaults to
                :data:`mayaUtils.DEFAULT_MIRROR_BLEND_FALLOFF` (``0.2``).
            tolerance (float, optional): Maximum distance between a vertex and
                the reflected position of its counterpart, in object units.
                Defaults to :data:`mayaUtils.DEFAULT_MIRROR_TOLERANCE`
                (``0.001``); only used by ``MirrorMapping.GEOMETRIC``.
            mapping (MirrorMapping | str): Source of the vertex pairing,
                ``MirrorMapping.SURFACE`` (default, samples the
                mirrored position through a temporary skinCluster
                transfer: fast and interpolated),
                ``MirrorMapping.GEOMETRIC`` (exact vertex pairing
                within ``tolerance``) or ``MirrorMapping.TOPOLOGICAL``.
            symmetry_edge (None | int | str | tuple | list): Edge lying on the
                symmetry line, required by ``MirrorMapping.TOPOLOGICAL``.

        Returns:
            numpy.ndarray: The mirrored weight map of ``shape_name``.

        Raises:
            ValueError: If the split map edit blendshape does not exist, if
                ``shape_name`` is not one of its weights, or if the mirror
                arguments are invalid.

        Example:
            >>> blue_steel = BlueSteelEditor("myRig")
            >>> values = blue_steel.mirror_edit_split_weight_map_values(
            ...     "mouth_left", mirror_direction="r<<l")
        """
        split_map_edit_blendshape = self.split_map_edit_blendshape
        if not split_map_edit_blendshape or not cmds.objExists(split_map_edit_blendshape):
            raise ValueError("Split map edit blendshape does not exist")
        split_map_edit_blendshape = Blendshape(split_map_edit_blendshape)
        return self._mirror_shape_weight_map_values(split_map_edit_blendshape,
                                                   shape_name,
                                                   action=action,
                                                   mirror_axis=mirror_axis,
                                                   mirror_direction=mirror_direction,
                                                   mirror_blend_falloff=mirror_blend_falloff,
                                                   tolerance=tolerance,
                                                   mapping=mapping,
                                                   symmetry_edge=symmetry_edge)

    # debug function to compare shapes. This will be removed on release
    def compare_shapes_debug(self):
        """DEBUG FUNCTION TO COMPARE SHAPES"""
        shapes = self.get_all_shapes()
        # let's make sure all shapes are unmuted
        self.unmute_all_shapes()
        unmmatched_shapes = []
        max_difference = 0.0
        max_diff_shape = None
        
        for shape in shapes:
            self.set_shape_pose(shape)
            # let's get the deformed vertices
            deformed_points = self.blendshape.get_base_deformed_points()
            # see if we can find a mesh with the same name of the pose
            if cmds.objExists(shape):
                # let's get the shape points
                shape_points = mayaUtils.get_points_as_numpy(shape)
                if shape_points.shape[1] == 4:
                    shape_points = shape_points[:, :3]
                # let's compare the two arrays
                are_close = np.allclose(shape_points, deformed_points)
                if not are_close:
                    # Calculate per-vertex vector differences
                    diff = shape_points - deformed_points
                    # Calculate the length (magnitude) of each difference vector
                    vector_lengths = np.linalg.norm(diff, axis=1)
                    # Get the maximum vector length
                    shape_max_diff = np.max(vector_lengths)
                    
                    # Track overall maximum
                    if shape_max_diff > max_difference:
                        max_difference = shape_max_diff
                        max_diff_shape = str(shape)
                    
                    unmmatched_shapes.append(shape)
                    print(f"Shape '{shape}': max difference = {shape_max_diff:.6f}")
        return unmmatched_shapes, max_difference, max_diff_shape


# masking
    def get_base_mesh_points(self):
        base_mesh = self.base_mesh
        if not base_mesh or not cmds.objExists(base_mesh):
            raise ValueError("Base mesh does not exist")
        return mayaUtils.get_mesh_raw_points(base_mesh)

    def get_deformed_mesh_points(self)->np.ndarray:
        """Capture the points of the deformed mesh as a numpy array.
        Parameters:
            disable_other_deformers (bool): Whether to temporarily disable other deformers
            while capturing the points.
        
        Returns:
            np.ndarray: The points of the deformed mesh as a numpy array.
        """

        points = mayaUtils.get_mesh_raw_points(self.base_mesh)

        return points

    @staticmethod
    def _normalize_masks(masks: dict) -> dict:
        """Normalize a set of per-vertex masks into a partition of unity.

        The ``unpropagated`` mask is the complement of the union of the shape
        masks, so every vertex has at least one non-zero weight and the column
        sums are always safe to divide by.

        Parameters:
            masks (dict): Mapping of mask name to a (N,) float/int numpy array.

        Returns:
            dict: Same keys with float32 arrays whose per-vertex sum is 1.0.
        """
        names = list(masks.keys())
        if not names:
            return {}
        arrays = [np.asarray(masks[name], dtype=np.float32) for name in names]
        stacked = np.vstack(arrays)
        sums = stacked.sum(axis=0)
        # Guard degenerate inputs even though 'unpropagated' normally prevents zero sums.
        sums[sums == 0.0] = 1.0
        stacked /= sums
        return {name: stacked[i] for i, name in enumerate(names)}

    @staticmethod
    def _blur_mask_borders(masks: dict,
                           neighbors_row: np.ndarray,
                           neighbors_col: np.ndarray,
                           strength: float,
                           iterations: int) -> dict:
        """Blur mask borders with a few Laplacian smoothing passes.

        The smoothing operator is linear and applied equally to every mask, so
        a normalized set of masks stays normalized (partition of unity is
        preserved) and no re-normalization is required afterwards.

        Parameters:
            masks (dict): Mapping of mask name to a (N,) float numpy array.
            neighbors_row (np.ndarray): Row indices of unique undirected edges.
            neighbors_col (np.ndarray): Column indices of unique undirected edges.
            strength (float): Blend factor per pass (0.0 keeps the mask,
                1.0 replaces a vertex with its neighbor average).
            iterations (int): Number of smoothing passes.

        Returns:
            dict: Same keys with blurred float32 arrays.
        """
        strength = float(strength)
        blurred = {}
        for name, mask in masks.items():
            values = np.asarray(mask, dtype=np.float32).copy()
            for _ in range(iterations):
                neighbor_sum = np.bincount(neighbors_row,
                                           weights=values[neighbors_col],
                                           minlength=values.size).astype(np.float32)
                degree = np.bincount(neighbors_row,
                                     minlength=values.size).astype(np.float32)
                neighbor_avg = neighbor_sum / np.maximum(degree, 1.0)
                # Isolated vertices have no neighbors; keep their value so the
                # smoothing operator maps the constant-1 mask to itself.
                neighbor_avg = np.where(degree > 0.0, neighbor_avg, values)
                values = (1.0 - strength) * values + strength * neighbor_avg
            blurred[name] = values
        return blurred

    def get_shapes_delta_masks(self,
                               shapes_list: list,
                               shapes_weights: list,
                               normalize: bool = True,
                               blur_iterations: int = 0,
                               blur_strength: float = 0.5,
                               progress_callback=None) -> dict:
        """Calculate delta masks for a list of shapes.

        The masks are normalized into a partition of unity so overlapping
        shapes share the delta instead of summing past 1.0. An optional mesh
        adjacency blur can soften the mask borders afterwards.

        Parameters:
            shapes_list (list): List of shape names to calculate delta masks for.
            shapes_weights (list): List of weights corresponding to each shape.
            normalize (bool): Whether to normalize the masks into a partition
                of unity before returning them. Defaults to True.
            blur_iterations (int): Number of Laplacian smoothing passes used
                to blur the mask borders. 0 disables blurring.
            blur_strength (float): Blend factor per blur pass (0.0..1.0).
            progress_callback (callable, optional): Called with the shape name
                after each shape mask is calculated. Used to advance a progress
                bar. Defaults to None.

        Returns:
            dict: A dictionary where keys are shape names and values are the
            per-vertex mask numpy arrays.
        """
        deltas = {}
        # let's store the pose 
        self._store_current_pose()
        self.disable_all_deformers()
        neutral = self.duplicate_base_mesh_neutral_state("TemporaryNeutral")
        base_points = mayaUtils.get_mesh_raw_points(neutral)

        total_vertices = base_points.shape[0]
        upropagated = np.ones(total_vertices, dtype=np.float32)
        try:
            for shape, shape_weight in zip(shapes_list, shapes_weights):
                self.set_shape_pose(shape)
                duplicated = self.duplicate_base_mesh_at_current_pose()
                deformed_points = mayaUtils.get_mesh_raw_points(duplicated)
                mask = np.zeros(total_vertices, dtype=np.float32)
                components = np.where(np.abs(deformed_points - base_points).max(axis=1) > 0.01)[0]
                mask[components] = 1.0
                upropagated[components] = 0.0
                deltas[shape] = mask * shape_weight
                cmds.delete(duplicated)
                if progress_callback is not None:
                    progress_callback(shape)
            deltas["unpropagated"] = upropagated

            if normalize:
                deltas = self._normalize_masks(deltas)

            if blur_iterations > 0:
                neighbors_row, neighbors_col = mayaUtils.get_mesh_vertex_neighbors(self.base_mesh)
                deltas = self._blur_mask_borders(deltas,
                                                 neighbors_row,
                                                 neighbors_col,
                                                 blur_strength,
                                                 blur_iterations)
        finally:
            # restore the pose after calculating deltas
            self._restore_stored_pose()
            self.enable_all_deformers()
            cmds.delete(neutral)
        
        return deltas

    def get_active_shapes(self) -> dict:
        """
        Get the list of active shapes based on their weight values.

        Returns:
            dict: Dictionary of active shape names with weight greater than 0.0 as keys and their weight values as values.
        """
        active_shapes = {}
        for weight in self.blendshape.weights:
            weight_value = self.blendshape.get_weight_value(weight)
            if weight_value > 0.0:
                active_shapes[str(weight)] = weight_value
        return active_shapes

    @undoable
    @timed
    def propagate_work_shape_to_active_shapes(self,
                                              work_shape: str,
                                              active_shapes: list,
                                              active_shapes_weights: list,
                                              normalize=True,
                                              blur_iterations=10,
                                              blur_strength=1.0):
        """
        Propagate the delta of the current work shape down to the active shapes
        duplicating the work shape and masking the delta according to the active shapes.
        The delta that cannot be propagated will stay in a work shape called unpropagated.
        Every work shape created by the propagation is moved into a Work Shapes tree
        folder named ``<work_shape>_Propagation`` (auto-uniquified on collision).
        Parameters:
            work_shape (str): The name of the work shape to propagate from.
            active_shapes (list): List of active shape names to propagate to.
            active_shapes_weights (list): List of weights corresponding to each active shape.
            normalize (bool): Whether to normalize the delta masks into a partition of unity.
            blur_iterations (int): Number of Laplacian smoothing passes used to blur mask borders.
            blur_strength (float): Blend factor per blur pass (0.0..1.0).

        Returns:
            None
        """
        work_shape_weight = self.work_blendshape.get_weight_by_name(work_shape)
        if work_shape_weight is None:
            raise ValueError(f"Work shape '{work_shape}' not found in the blendshape.")
        
        if not active_shapes:
            raise ValueError(f"No active shapes selected.")
        active_shapes = [self.get_shape(shape_name) for shape_name in active_shapes]
        # --- Start the progress bar ---
        gMainProgressBar = mel.eval('$tmp = $gMainProgressBar')
        # one step per delta mask plus one per propagated shape ("unpropagated" included)
        total_steps = 2 * len(active_shapes) + 1
        multi_mesh = None
        regenerated = None

        class _PropagationCancelled(Exception):
            pass

        def advance(status):
            if cmds.progressBar(gMainProgressBar, query=True, isCancelled=True):
                raise _PropagationCancelled()
            cmds.progressBar(gMainProgressBar, edit=True, step=1, status=status)

        cmds.progressBar(gMainProgressBar, edit=True,
                         beginProgress=True,
                         isInterruptable=True,
                         status=f"Propagating work shape '{work_shape}'...",
                         maxValue=total_steps)
        # the work shapes created by this propagation, grouped at the end
        created_work_shapes = []
        try:
            self.apply_masked_weight_maps_to_work_shapes([work_shape])
            # we need the absolute deltas for the active shapes.
            active_deltas = self.get_shapes_delta_masks(active_shapes,
                                                        active_shapes_weights,
                                                        normalize=normalize,
                                                        blur_iterations=blur_iterations,
                                                        blur_strength=blur_strength,
                                                        progress_callback=lambda shape: advance(f"Calculating delta mask: {shape}..."))
            # we need to regenerate the target to quickly connect it to the newly generated shapes
            regenerated = self.work_blendshape.regenerate_target(work_shape_weight.id)
            multi_mesh = self.duplicate_base_mesh_neutral_state("multi_mesh")
            multi_mesh_blend = Blendshape.create("MultiMeshBlend",multi_mesh)
            multi_weight = multi_mesh_blend.add_target("weight_multiplier", regenerated[0])
            multi_mesh_blend.set_weight_value(multi_weight, 1.0)
            for shape in active_deltas:
                advance(f"Propagating work shape: {shape}...")
                mask_weight = self.blendshape.get_weight_by_name(shape)
                mask_weight_value = 1.0
                if mask_weight is not None:
                    mask_weight_value = self.blendshape.get_weight_value(mask_weight)
                multi_weight_val = 1.0 / mask_weight_value
                multi_mesh_blend.set_weight_value(multi_weight, multi_weight_val)
                mask = active_deltas.get(shape, None)
                if mask is None:
                    print(f"No mask found for shape '{shape}', skipping.")
                    continue
                work_shape_name = f"{shape}_decomp" if shape=="unpropagated" else f"{shape}"
                current_work_shape = self.add_work_shape(name=work_shape_name,
                                                         target_object=multi_mesh)
                # add_work_shape returns a Weight whose str() is the actual stored name
                created_work_shapes.append(str(current_work_shape))
                if shape == "unpropagated":
                    unpropagated_work_shape = current_work_shape
                # now we need to set the weights
                self.work_blendshape.set_weight_map_values(current_work_shape.id, mask.tolist())
                # we can connect the new workshape to the active shape
                if shape == "unpropagated":
                    continue
                self.connect_work_blendshape_weight_to_blendshape_weight(current_work_shape, shape)
            # Mask normalization/blurring is handled by get_shapes_delta_masks.
            self.work_blendshape.set_weight_value(unpropagated_work_shape, 1.0)
            drivers = self.get_work_shape_driver_shapes(work_shape)
            if drivers:
                self.disconnect_work_shape_drivers(work_shape,drivers)
            self.work_blendshape.set_weight_value(work_shape_weight, 0.0)
            # gather every propagated work shape under a dedicated folder
            group_name = f"{work_shape}_Propagation"
            self._group_work_shapes(group_name, created_work_shapes)
        except _PropagationCancelled:
            print(f"Propagation of work shape '{work_shape}' cancelled.")
            # still group whatever was created before the cancellation
            group_name = f"{work_shape}_Propagation"
            self._group_work_shapes(group_name, created_work_shapes)
        finally:
            # --- End the progress bar ---
            cmds.progressBar(gMainProgressBar, edit=True, endProgress=True)
            if multi_mesh is not None and cmds.objExists(multi_mesh):
                cmds.delete(multi_mesh)
            if regenerated is not None and cmds.objExists(regenerated[0]):
                cmds.delete(regenerated[0])
            # refreshing the viewport to remove the progress bar artifacts
            cmds.refresh(force=True)

    def _group_work_shapes(self, group_name: str, work_shape_names: list) -> str:
        """
        Group a list of work shapes into a dedicated folder.
        Parameters:
            group_name (str): The name of the folder to create.
            work_shape_names (list): Names of the work shapes to move into the
                folder.

        Returns:
            str: The created folder name, or an empty string when nothing was
            grouped.
        """
        work_shape_names = [str(name) for name in (work_shape_names or []) if name]
        if not work_shape_names:
            return ""
        try:
            store = self._work_shape_sorting_store()
            created = store.group(work_shape_names, group_name)
            if created:
                store.save(self)
            return created
        except Exception as exc:
            if VERBOSE:
                print(f"Could not group propagated work shapes under '{group_name}': {exc}")
            return ""

    @undoable
    def create_shapes_rom(self,
                          shapes_list: list,
                          start_frame: int = 0,
                          frame_length: int = 10,
                          pose_length: int = 1) -> list:
        """
        Create a range of motion (ROM) for the given shapes.

        The existing animation of the face control is broken first, then one
        neutral pose and one pose per shape are keyed on evenly spaced frames.

        Parameters:
            shapes_list (list): The list of shapes to create the ROM for.
            start_frame (int): Frame the ROM starts on. Any integer is valid,
                negative frames included. Defaults to 0.
            frame_length (int): Frames between the neutral pose and the pose of
                each shape. Minimum 1. Defaults to 10.
            pose_length (int, optional): Frames each pose is held. Minimum 1,
                where 1 keys the pose on a single frame. Defaults to 1.

        Returns:
            list: The list of frames created for the ROM.
        Example:
            >>> editor.create_shapes_rom(["jawOpen", "lipCornerPuller"], start_frame=0)
            [0, 10, 20, 30]
        """
        start_frame = int(start_frame)
        frame_length = max(1, int(frame_length))
        pose_length = max(1, int(pose_length)) - 1
        frames_created = []
        shapes_list = ShapeList(shapes_list)
        # we need to break all the animation channels for each shape
        keyable_channels = self.get_face_ctrl_keyable_attributes()
        self.break_shape_connections(keyable_channels)
        # got the start frame for the ROM
        cmds.currentTime(start_frame, edit=True)
        current_frame = start_frame
        for shape in shapes_list.sort_for_display():
            self.zero_out()
            self.key_face_ctrl( current_frame)
            frames_created.append(current_frame)
            current_frame += frame_length
            self.set_shape_pose(shape)
            self.key_face_ctrl(current_frame)
            frames_created.append(current_frame)
            if pose_length > 0:
                current_frame += pose_length
                self.key_face_ctrl(current_frame)
                frames_created.append(current_frame)
            current_frame += frame_length
        # setting the timeline range with the start and the last created frame
        if frames_created:
            cmds.playbackOptions(min=frames_created[0], max=frames_created[-1])
        return frames_created