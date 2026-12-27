# SPDX-License-Identifier: LGPL-2.1-or-later
"""Linear static analysis of one solid: Gmsh makes the mesh, CalculiX solves, both as separate programs.

Lengths in mm, forces in N, stresses in MPa.
"""
import os
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field

import FreeCAD
import numpy as np

from .errors import PartdownError
from partdown.i18n import tr


@dataclass
class Clamp:
    name: str
    faces: list                 # numbers of the solid's faces, from 0
    between: dict = field(default_factory=dict)   # axis -> (low, high)
    rests: bool = False


@dataclass
class Force:
    name: str
    faces: list
    force: tuple = (0, 0, 0)
    pressure: float = 0.0
    torque: tuple = (0, 0, 0)
    through: tuple = None
    spot: tuple = None


@dataclass
class Solution:
    points: np.ndarray
    shift: np.ndarray            # displacement of each node
    stress: np.ndarray           # von Mises at each node
    tension: np.ndarray          # largest principal stress
    skin: np.ndarray             # corner triangles of the surface
    peak: float = 0.0
    peak_at: tuple = (0, 0, 0)
    rim_peak: float = 0.0        # beside a clamp or a load, where the mesh decides
    peak_tension: float = 0.0
    deflection: float = 0.0
    size: float = 0.0
    reaction: float = 0.0        # how far the clamps' answer is from the loads, as a share
    buckling: float = None


def program(name):
    """gmsh or ccx: the one that comes with FreeCAD, else one on the path."""
    ext = ".exe" if os.name == "nt" else ""
    home = FreeCAD.getHomePath()
    for p in (os.path.join(home, "bin", name + ext), os.path.join(os.path.dirname(sys.executable), name + ext)):
        if os.path.isfile(p):
            return p
    p = shutil.which(name)
    if p:
        return p
    raise PartdownError(tr("the program {0} can't be found; it comes with FreeCAD", name))


class Cancelled(PartdownError):
    pass


def run(cmd, folder, env=None, alive=None, limit=1800):
    """Run a program without a console window. ``alive()`` is called while waiting; False stops it."""
    flags = 0x08000000 if os.name == "nt" else 0
    e = dict(os.environ)
    e.update(env or {})
    with open(os.path.join(folder, os.path.basename(cmd[0]) + ".log"), "wb") as log:
        p = subprocess.Popen(cmd, cwd=folder, stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, env=e,
                             creationflags=flags)
        waited = 0.0
        while True:
            try:
                p.wait(0.05)
                break
            except subprocess.TimeoutExpired:
                waited += 0.05
                if waited > limit or (alive is not None and alive() is False):
                    p.kill()
                    p.wait()
                    raise Cancelled(tr("calculation stopped") if waited <= limit else tr("calculation too long, stopped")) from None
    with open(log.name, "rb") as f:
        text = f.read().decode("utf-8", "replace")
    return p.returncode, text


def openmp(folder):
    """The environment in which Gmsh finds its OpenMP library on Windows.

    FreeCAD's gmsh.dll asks for libomp140.x86_64.dll, that only Visual Studio installs. FreeCAD has the same LLVM library under
    its usual name, libomp.dll: give Gmsh a copy with the name that it wants. Windows' own copy, if any, still comes first.
    """
    ours = os.path.join(FreeCAD.getHomePath(), "bin", "libomp.dll")
    if os.name != "nt" or not os.path.isfile(ours):
        return {}
    shutil.copyfile(ours, os.path.join(folder, "libomp140.x86_64.dll"))
    return {"PATH": folder + os.pathsep + os.environ.get("PATH", "")}


def why(program, code, log):
    """What to tell of a program that failed: its own errors, else its last lines, and its exit code."""
    lines = [ln.strip() for ln in log.splitlines() if ln.strip()]
    said = [ln for ln in lines if "ERROR" in ln.upper()][:2] or lines[-2:]
    if code:
        said.append(tr("{0} stopped with code {1}.", program, hex(code & 0xFFFFFFFF)))
    if code & 0xFFFFFFFF == 0xC0000135:
        said.append(tr("Windows does not find a file that it needs."))
    return " ".join(said)


# ---------------------------------------------------------------- mesh
def mesh(shape, size, folder, alive=None, fine=()):
    """(points, tetrahedra of 10 nodes, {face: triangles of 6 nodes})"""
    shape.exportBrep(os.path.join(folder, "part.brep"))
    n = len(shape.Faces)
    geo = ['SetFactory("OpenCASCADE");', 'Merge "part.brep";', "General.Terminal = 1;",
           f"Mesh.MeshSizeMax = {size:.6g};", f"Mesh.MeshSizeMin = {size / 12:.6g};", "Mesh.MeshSizeFromCurvature = 14;",
           "Mesh.ElementOrder = 2;", "Mesh.SecondOrderLinear = 0;", "Mesh.HighOrderOptimize = 1;", "Mesh.Algorithm3D = 10;",
           "Mesh.MshFileVersion = 2.2;", "Mesh.Binary = 0;", "Mesh.SaveAll = 0;", "Physical Volume(1) = Volume{:};"]
    for i in range(1, n + 1):
        geo.append(f"Physical Surface({i + 1}) = {{{i}}};")
    if fine:
        # smaller elements around the place of the first solution's peak
        geo += ["Field[1] = Ball;", f"Field[1].Radius = {fine[1]:.6g};", f"Field[1].Thickness = {fine[1] * 2:.6g};",
                f"Field[1].VIn = {fine[2]:.6g};", f"Field[1].VOut = {size:.6g};", f"Field[1].XCenter = {fine[0][0]:.6g};",
                f"Field[1].YCenter = {fine[0][1]:.6g};", f"Field[1].ZCenter = {fine[0][2]:.6g};", "Background Field = 1;"]
    with open(os.path.join(folder, "part.geo"), "w") as f:
        f.write("\n".join(geo) + "\n")
    out = os.path.join(folder, "part.msh")
    if os.path.exists(out):
        os.remove(out)
    code, log = run([program("gmsh"), "part.geo", "-3", "-nt", str(min(8, os.cpu_count() or 1)), "-o", "part.msh"], folder, openmp(folder), alive)
    if not os.path.exists(out):
        raise PartdownError(tr("the part could not be meshed: ") + why("Gmsh", code, log))
    return read_msh(out, n)


def read_msh(path, nfaces):
    with open(path, "rb") as f:
        lines = f.read().splitlines()  # Windows ends them with \r\n
    k = lines.index(b"$Nodes")
    n = int(lines[k + 1])
    raw = np.array(b" ".join(lines[k + 2:k + 2 + n]).split(), float).reshape(-1, 4)
    ids = raw[:, 0].astype(int)
    index = np.full(ids.max() + 1, -1)
    index[ids] = np.arange(n)
    k = lines.index(b"$Elements")
    m = int(lines[k + 1])
    tets, tris = [], {i: [] for i in range(nfaces)}
    for ln in lines[k + 2:k + 2 + m]:
        p = ln.split()
        nt = int(p[2])
        if p[1] == b"11":
            tets.append(p[3 + nt:])
        elif p[1] == b"9":
            tris[int(p[3]) - 2].append(p[3 + nt:])
    if not tets:
        raise PartdownError(tr("the mesh is empty"))
    tets = index[np.array(tets, int)]
    tris = {i: index[np.array(t, int)] if t else np.zeros((0, 6), int) for i, t in tris.items()}
    used = np.unique(tets)
    back = np.full(n, -1)
    back[used] = np.arange(len(used))
    return raw[used, 1:], back[tets], {i: back[t] for i, t in tris.items()}


# ---------------------------------------------------------------- loads
_G = np.array([[1 / 6, 1 / 6], [2 / 3, 1 / 6], [1 / 6, 2 / 3]])


def _shape6(r, s):
    t = 1 - r - s
    n = np.array([t * (2 * t - 1), r * (2 * r - 1), s * (2 * s - 1), 4 * r * t, 4 * r * s, 4 * s * t])
    dr = np.array([1 - 4 * t, 4 * r - 1, 0, 4 * (t - r), 4 * s, -4 * s])
    ds = np.array([1 - 4 * t, 0, 4 * s - 1, -4 * r, 4 * r, 4 * (t - s)])
    return n, dr, ds


def integrate(points, tris, traction):
    """Nodal forces of a traction f(positions, normals times area) over the triangles; its exact consistent form."""
    out = np.zeros_like(points)
    p = points[tris]
    for r, s in _G:
        n, dr, ds = _shape6(r, s)
        x = np.einsum("i,eij->ej", n, p)
        a = np.cross(np.einsum("i,eij->ej", dr, p), np.einsum("i,eij->ej", ds, p)) / 6
        t = traction(x, a)
        for k in range(6):
            np.add.at(out, tris[:, k], n[k] * t)
    return out


def outward(points, tets, tris):
    """Turn each triangle so that its normal leaves the solid."""
    faces = np.concatenate([tets[:, [0, 1, 2]], tets[:, [0, 1, 3]], tets[:, [0, 2, 3]], tets[:, [1, 2, 3]]])
    opp = np.concatenate([tets[:, 3], tets[:, 2], tets[:, 1], tets[:, 0]])
    key = {tuple(k): o for k, o in zip(np.sort(faces, 1).tolist(), opp.tolist())}
    out = {}
    for i, t in tris.items():
        if not len(t):
            out[i] = t
            continue
        o = np.array([key.get(tuple(sorted(k)), -1) for k in t[:, :3].tolist()])
        n = np.cross(points[t[:, 1]] - points[t[:, 0]], points[t[:, 2]] - points[t[:, 0]])
        flip = ((points[o] - points[t[:, 0]]) * n).sum(1) > 0
        t = t.copy()
        t[flip] = t[flip][:, [0, 2, 1, 5, 4, 3]]
        out[i] = t
    return out


def nodal_forces(points, tris, f, shape):
    if f.spot is not None:
        c = np.array(f.spot, float)
        r = 0.03 * max(shape.BoundBox.DiagonalLength, 1e-6)
        allt = np.concatenate([t for t in tris.values() if len(t)])
        mid = points[allt[:, :3]].mean(1)
        d = np.linalg.norm(mid - c, axis=1)
        t = allt[d < max(r, d.min() * 1.01 + 1e-9)]
    else:
        t = np.concatenate([tris[i] for i in f.faces]) if f.faces else np.zeros((0, 6), int)
    if not len(t):
        raise PartdownError(tr("'{0}': the face has no mesh element", f.name))
    if f.pressure:
        return integrate(points, t, lambda x, a: -a * f.pressure)
    want = np.array(f.force, float)
    size = np.linalg.norm(want)
    out = np.zeros_like(points)
    if size:
        d = want / size
        bore = f.spot is None and all(type(shape.Faces[i].Surface).__name__ == "Cylinder" for i in f.faces)
        if bore:
            ax = shape.Faces[f.faces[0]].Surface.Axis
            bore = abs(np.dot(d, tuple(ax))) < 0.2
        if bore:
            # as a close pin: only where the wall faces the push
            raw = integrate(points, t, lambda x, a: -a * np.maximum(0, -(a @ d) / np.maximum(np.linalg.norm(a, axis=1), 1e-30))[:, None])
            got = raw.sum(0)
            along = got @ d
            if along > 1e-12:
                out = raw * size / along
            else:
                bore = False
        if not bore:
            raw = integrate(points, t, lambda x, a: np.linalg.norm(a, axis=1)[:, None] * d)
            out = raw * size / np.linalg.norm(raw.sum(0))
    c = _center(points, t)
    moment = np.array(f.torque, float)
    if f.through is not None:
        moment = moment + np.cross(np.array(f.through, float) - c, want)
    if np.linalg.norm(moment) > 0:
        w = np.linalg.norm(integrate(points, t, lambda x, a: np.linalg.norm(a, axis=1)[:, None] * np.array([1, 0, 0])), axis=1)
        q = points - c
        inertia = np.einsum("n,nij->ij", w, (q ** 2).sum(1)[:, None, None] * np.eye(3) - q[:, :, None] * q[:, None, :])
        turn = np.linalg.solve(inertia + np.eye(3) * 1e-12 * np.trace(inertia), moment)
        out = out + np.cross(turn, q) * w[:, None]
    return out


def _center(points, t):
    a = np.linalg.norm(np.cross(points[t[:, 1]] - points[t[:, 0]], points[t[:, 2]] - points[t[:, 0]]), axis=1)
    return (points[t[:, :3]].mean(1) * a[:, None]).sum(0) / a.sum()


# ---------------------------------------------------------------- solver
def _write(path, points, tets, modulus, poisson, held, loads, normals, density=0.0, down=None, buckle=None):
    with open(path, "w") as f:
        f.write("*NODE, NSET=NALL\n")
        n = len(points)
        np.savetxt(f, np.column_stack([np.arange(1, n + 1), points]), fmt="%d,%.10g,%.10g,%.10g")
        f.write("*ELEMENT, TYPE=C3D10, ELSET=EALL\n")
        order = tets[:, [0, 1, 2, 3, 4, 5, 6, 7, 9, 8]] + 1
        np.savetxt(f, np.column_stack([np.arange(1, len(tets) + 1), order]), fmt="%d", delimiter=",")
        f.write(f"*MATERIAL, NAME=M\n*ELASTIC\n{modulus:.10g},{poisson:.10g}\n*DENSITY\n{density or 1e-12:.10g}\n")
        f.write("*SOLID SECTION, ELSET=EALL, MATERIAL=M\n")
        for k, (nodes, axis) in enumerate(normals):
            other = np.cross(axis, [0, 0, 1] if abs(axis[2]) < 0.9 else [1, 0, 0])
            f.write(f"*NSET, NSET=R{k}\n")
            f.write("\n".join(f"{i + 1}," for i in nodes) + "\n")
            f.write(f"*TRANSFORM, NSET=R{k}, TYPE=R\n" + ",".join(f"{v:.10g}" for v in (*axis, *other)) + "\n")
        f.write("*BOUNDARY\n")
        for i in held:
            f.write(f"{i + 1},1,3,0.\n")
        for nodes, _ in normals:
            for i in nodes:
                f.write(f"{i + 1},1,1,0.\n")
        for case in loads:
            f.write("*STEP\n*STATIC\n*CLOAD, OP=NEW\n")
            on = np.nonzero(np.abs(case).max(1) > 0)[0]
            for i in on:
                for k in range(3):
                    if case[i, k]:
                        f.write(f"{i + 1},{k + 1},{case[i, k]:.10g}\n")
            f.write("*NODE FILE\nU,RF\n*EL FILE\nS\n*END STEP\n")
        if buckle is not None:
            f.write(f"*STEP\n*BUCKLE\n{buckle}\n*CLOAD, OP=NEW\n")
            on = np.nonzero(np.abs(loads[0]).max(1) > 0)[0]
            for i in on:
                for k in range(3):
                    if loads[0][i, k]:
                        f.write(f"{i + 1},{k + 1},{loads[0][i, k]:.10g}\n")
            f.write("*NODE FILE\nU\n*END STEP\n")


def read_frd(path, n):
    """[{'DISP': (n, 3), 'STRESS': (n, 6), 'FORC': …}] for each step."""
    steps = []
    with open(path, "rb") as f:
        data = f.read().replace(b"\r\n", b"\n")
    pos = 0
    while True:
        k = data.find(b"\n -4  ", pos)
        if k < 0:
            break
        name = data[k + 6:k + 14].strip().decode()
        start = data.find(b"\n -1", k)
        end = data.find(b"\n -3", k)
        pos = end
        if name not in ("DISP", "STRESS", "FORC") or start < 0:
            continue
        cols = 6 if name == "STRESS" else 3
        rows = data[start + 1:end].split(b"\n")
        width = 13 + 12 * cols
        rows = [r for r in rows if r.startswith(b" -1")]
        arr = np.frombuffer(b"".join(r[:width].ljust(width) for r in rows), dtype="S1").reshape(len(rows), width)
        idx = arr[:, 3:13].copy().view("S10").ravel().astype(int) - 1
        vals = arr[:, 13:].copy().view("S12").reshape(len(rows), cols).astype(float)
        full = np.zeros((n, cols))
        full[idx] = vals
        if name == "DISP" or not steps:
            steps.append({})
        steps[-1][name] = full
    return steps


def von_mises(s):
    x, y, z, xy, yz, zx = s.T
    return np.sqrt(0.5 * ((x - y) ** 2 + (y - z) ** 2 + (z - x) ** 2) + 3 * (xy ** 2 + yz ** 2 + zx ** 2))


def principal(s):
    x, y, z, xy, yz, zx = s.T
    m = np.stack([np.stack([x, xy, zx], 1), np.stack([xy, y, yz], 1), np.stack([zx, yz, z], 1)], 1)
    return np.linalg.eigvalsh(m)[:, -1]


def solve(shape, clamps, forces, modulus, poisson, size=None, density=0.0, down=None, alive=None, buckling=False, fine=(), weight=True):
    """One mesh, one answer. Density in kg/m3."""
    shape = shape.Solids[0] if len(shape.Solids) == 1 else shape
    if len(shape.Solids) > 1:
        raise PartdownError(tr("the part is in several pieces: a test solves only one solid"))
    folder = tempfile.mkdtemp(prefix="partdown-essai-")
    try:
        points, tets, tris = mesh(shape, size or mesh_size(shape), folder, alive, fine)
        tris = outward(points, tets, tris)
        load = sum(nodal_forces(points, tris, f, shape) for f in forces) if forces else np.zeros_like(points)
        held, rests = set(), []
        for c in clamps:
            t = np.concatenate([tris[i] for i in c.faces])
            nodes = np.unique(t)
            for ax, (lo, hi) in c.between.items():
                v = points[nodes, "xyz".index(ax)]
                nodes = nodes[(v >= lo - 1e-6) & (v <= hi + 1e-6)]
            if not len(nodes):
                raise PartdownError(tr("'{0}' holds no point of the part", c.name))
            if c.rests:
                a = points[t[0, :3]]
                nrm = np.cross(a[1] - a[0], a[2] - a[0])
                rests.append((nodes, nrm / np.linalg.norm(nrm)))
            else:
                held |= set(nodes.tolist())
        rests = [(np.array([i for i in nodes if i not in held], int), ax) for nodes, ax in rests]
        cases = [load]
        rho = density * 1e-12       # t/mm3
        w = shape.Volume * rho * 9806.65
        if weight and density and down is not None and np.linalg.norm(down) and w > 0.002 * max(np.abs(load.sum(0)).max(), 1e-9):
            cases.append(body_force(points, tets, np.array(down, float) / np.linalg.norm(down) * rho * 9806.65))
        env = {"OMP_NUM_THREADS": str(min(8, os.cpu_count() or 1))}
        for _ in range(12):
            _write(os.path.join(folder, "job.inp"), points, tets, modulus, poisson, sorted(held), cases, rests, rho,
                   buckle=1 if buckling else None)
            code, log = run([program("ccx"), "-i", "job"], folder, env, alive)
            frd = os.path.join(folder, "job.frd")
            steps = read_frd(frd, len(points)) if os.path.exists(frd) else []
            if len(steps) < len(cases) or "STRESS" not in steps[0]:
                raise PartdownError(tr("the calculation failed: the part may not be held well enough. ") + why("CalculiX", code, log))
            if not rests:
                break
            # a rest only pushes: let go of the points that it would pull
            total = steps[0]["FORC"] + (steps[1]["FORC"] if len(cases) > 1 else 0)
            loose = False
            nxt = []
            for nodes, ax in rests:
                r = total[nodes] @ ax
                keep = r <= 1e-9 * max(np.abs(r).max(), 1e-30)
                loose |= not keep.all()
                nxt.append((nodes[keep], ax))
            rests = nxt
            if not loose:
                break
        out = None
        for combo in ([0], [0, 1]) if len(cases) > 1 else ([0],):
            u = sum(steps[k]["DISP"] for k in combo)
            s = sum(steps[k]["STRESS"] for k in combo)
            sol = _judge(points, tets, tris, u, s, shape, forces, held, rests)
            if out is None or sol.peak > out.peak:
                out = sol
        rf = steps[0]["FORC"].sum(0) if "FORC" in steps[0] else np.zeros(3)
        applied = load.sum(0)
        ref = max(np.linalg.norm(applied), np.abs(load).sum() * 1e-3, 1e-12)
        out.reaction = float(min(np.linalg.norm(rf + applied), np.linalg.norm(rf - applied), np.linalg.norm(rf)) / ref)
        out.size = size or mesh_size(shape)
        if np.abs(out.shift).max() > 50 * shape.BoundBox.DiagonalLength or not np.isfinite(out.peak):
            raise PartdownError(tr("the part is not held well enough: it moves off under the load"))
        if buckling:
            out.buckling = _buckling(os.path.join(folder, "job.dat"))
        return out
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def _buckling(path):
    try:
        with open(path) as f:
            text = f.read()
    except OSError:
        return None
    k = text.find("B U C K L I N G")
    vals = []
    for ln in text[k:].splitlines()[1:] if k >= 0 else []:
        p = ln.split()
        if len(p) == 2 and p[0].isdigit():
            vals.append(float(p[1]))
    vals = [v for v in vals if v > 0]
    return min(vals) if vals else None


def body_force(points, tets, g):
    """Nodal forces of a uniform force per volume, for tetrahedra of 10 nodes."""
    a = points[tets[:, 0]]
    v = np.abs(np.einsum("ij,ij->i", np.cross(points[tets[:, 1]] - a, points[tets[:, 2]] - a), points[tets[:, 3]] - a)) / 6
    out = np.zeros_like(points)
    for k in range(10):
        np.add.at(out, tets[:, k], (v * (-1 / 20 if k < 4 else 1 / 5))[:, None] * g)
    return out


def _judge(points, tets, tris, u, s, shape, forces, held, rests):
    vm, pr = von_mises(s), principal(s)
    skin = np.concatenate([t[:, :3] for t in tris.values() if len(t)])
    # beside a clamp's or a load's rim the stress follows the mesh, not the part
    faces_f = {i for f in forces for i in f.faces}
    special = [np.array(sorted(held), int)] if held else []
    special += [n for n, _ in rests]
    if faces_f:
        special.append(np.unique(np.concatenate([tris[i] for i in faces_f])))
    for f in forces:
        if f.spot is not None:
            d = np.linalg.norm(points - np.array(f.spot), axis=1)
            special.append(np.nonzero(d < 0.045 * shape.BoundBox.DiagonalLength)[0])
    mark = np.zeros(len(points), bool)
    for n in special:
        mark[n] = True
    # The points of the clamps and loads themselves are left out; those one element away are kept.
    free = ~mark if (~mark).sum() > 50 else np.ones(len(points), bool)
    k = int(np.argmax(np.where(free, vm, -1)))
    size = np.linalg.norm(u, axis=1)
    return Solution(points, u, vm, pr, skin, float(vm[k]), tuple(points[k]), float(vm[mark].max()) if mark.any() else 0.0,
                    float(pr[free].max()), float(size.max()))


def mesh_size(shape):
    """Elements small enough for a few across the usual wall, but not too many."""
    wall = 2 * shape.Volume / max(shape.Area, 1e-9)
    return float(np.clip(wall * 1.1, (shape.Volume / 60000) ** (1 / 3) * 1.6, shape.BoundBox.DiagonalLength / 12))
