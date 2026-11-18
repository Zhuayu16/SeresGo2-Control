"""Convert Unitree's seven Z-up DAE meshes to a compact Qt preview asset."""

import argparse
from pathlib import Path

import collada
import numpy as np

TRIANGLES = {"base": 2000, "hip": 330, "thigh": 420, "calf": 230, "foot": 100}


def simplify(vertices, faces, budget):
    from vtkmodules.util.numpy_support import (
        numpy_to_vtk,
        numpy_to_vtkIdTypeArray,
        vtk_to_numpy,
    )
    from vtkmodules.vtkCommonCore import vtkPoints
    from vtkmodules.vtkCommonDataModel import vtkCellArray, vtkPolyData
    from vtkmodules.vtkFiltersCore import vtkQuadricClustering, vtkQuadricDecimation

    used, remapped = np.unique(faces.ravel(), return_inverse=True)
    points = vtkPoints()
    points.SetData(numpy_to_vtk(np.ascontiguousarray(vertices[used]), deep=True))
    cells = vtkCellArray()
    cells.SetData(numpy_to_vtkIdTypeArray(np.arange(0, faces.size + 1, 3), deep=True),
                  numpy_to_vtkIdTypeArray(remapped.astype(np.int64), deep=True))
    mesh = vtkPolyData()
    mesh.SetPoints(points)
    mesh.SetPolys(cells)
    decimate = vtkQuadricDecimation()
    decimate.SetInputData(mesh)
    decimate.SetTargetReduction(max(0, 1 - budget / len(faces)))
    decimate.VolumePreservationOn()
    decimate.Update()
    result = decimate.GetOutput()
    if result.GetNumberOfPolys() > budget * 1.2:
        # Some material submeshes have non-manifold edges and cannot reach the target by edge collapse.
        extent = np.ptp(vertices[used], axis=0)
        clustering = vtkQuadricClustering()
        clustering.SetInputData(mesh)
        clustering.AutoAdjustNumberOfDivisionsOff()
        clustering.UseInputPointsOn()
        best, error = vtkPolyData(), len(faces)
        low, high = 4, 120
        while low <= high:
            divisions = (low + high) // 2
            bins = np.maximum(2, np.round(extent / max(extent) * divisions).astype(int))
            clustering.SetNumberOfDivisions(*bins.tolist())
            clustering.Update()
            count = clustering.GetOutput().GetNumberOfPolys()
            if count and abs(count - budget) < error:
                best.DeepCopy(clustering.GetOutput())
                error = abs(count - budget)
            if count > budget:
                high = divisions - 1
            else:
                low = divisions + 1
        if best.GetNumberOfPolys():
            result = best
    topology = vtk_to_numpy(result.GetPolys().GetConnectivityArray()).reshape(-1, 3).copy()
    return vtk_to_numpy(result.GetPoints().GetData()).copy(), topology


def full_detail(parts, unit):
    vertices, indices = [], []
    offset = 0
    for part in parts:
        corners = np.column_stack((part.vertex_index.ravel(), part.normal_index.ravel()))
        unique, mapping = np.unique(corners, axis=0, return_inverse=True)
        positions = part.vertex[unique[:, 0]] * unit
        normals = part.normal[unique[:, 1]]
        colors = np.tile(part.material.effect.diffuse[:3], (len(unique), 1))
        vertices.append(np.column_stack((positions, normals, colors)))
        indices.append(mapping + offset)
        offset += len(unique)
    return np.vstack(vertices).astype(np.float32), np.concatenate(indices).astype(np.uint32)


def build(source, output, detailed=False):
    asset = {}
    for name in (*TRIANGLES, "thigh_mirror", "calf_mirror"):
        model = collada.Collada(str(source / f"{name}.dae"))
        if model.assetInfo.upaxis != collada.asset.UP_AXIS.Z_UP:
            raise ValueError(f"Expected a Z-up mesh: {name}")
        parts = [part for geom in model.scene.objects("geometry") for part in geom.primitives()]
        if detailed:
            asset[f"{name}_vertices"], asset[f"{name}_indices"] = full_detail(parts, model.assetInfo.unitmeter)
            continue
        face_count = sum(len(part) for part in parts)
        budget = TRIANGLES[name.split("_")[0]]
        offset = 0
        points, faces, materials = [], [], []
        for part in parts:
            quota = max(40, round(budget * len(part) / face_count))
            vertices, indices = simplify(part.vertex, part.vertex_index, quota)
            points.append(vertices * model.assetInfo.unitmeter)
            faces.append(indices + offset)
            materials.append(np.tile(part.material.effect.diffuse[:3], (len(indices), 1)))
            offset += len(vertices)
        asset[f"{name}_points"] = np.vstack(points).astype(np.float32)
        asset[f"{name}_faces"] = np.vstack(faces).astype(np.int32)
        asset[f"{name}_colors"] = np.vstack(materials).astype(np.float32)
    output.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(output, **asset)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dae_directory", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--full-detail", action="store_true", help="Keep original triangles and authored normals")
    args = parser.parse_args()
    build(args.dae_directory, args.output, args.full_detail)
