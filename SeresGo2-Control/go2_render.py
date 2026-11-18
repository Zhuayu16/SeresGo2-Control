"""Render the original Go2 mesh with Qt's OpenGL context and a depth buffer."""

from functools import lru_cache
from zipfile import BadZipFile

import numpy as np
from qtpy import QtGui as G
from qtpy import QtOpenGL as O

from go2_model import MESH_PATH

DETAIL_MESH = MESH_PATH.with_name("detail.npz")
GL_TRIANGLES = 0x0004
GL_DEPTH_TEST = 0x0B71
GL_FLOAT = 0x1406
GL_CLEAR_COLOR_DEPTH = 0x4100
GL_RGBA8 = 0x8058

VERTEX = """
#version 120
attribute vec3 point;
attribute vec3 normal;
attribute vec3 diffuse;
uniform mat4 placement;
uniform mat3 normalPlacement;
uniform mat4 viewProjection;
varying vec3 worldNormal;
varying vec3 color;
void main() {
    gl_Position = viewProjection * placement * vec4(point, 1.0);
    worldNormal = normalPlacement * normal;
    color = diffuse;
}
""".lstrip()

FRAGMENT = """
#version 120
varying vec3 worldNormal;
varying vec3 color;
void main() {
    vec3 n = normalize(worldNormal);
    float key = max(dot(n, normalize(vec3(0.35, -0.5, 0.8))), 0.0);
    float fill = max(dot(n, normalize(vec3(-0.55, 0.55, 0.60))), 0.0);
    vec3 linearColor = vec3(0.012) + color * (0.34 + 0.57 * key + 0.19 * fill);
    gl_FragColor = vec4(pow(clamp(linearColor, 0.0, 1.0), vec3(0.454545)), 1.0);
}
""".lstrip()


def qt_matrix(matrix):
    return G.QMatrix4x4(*matrix.ravel().tolist())


class Go2Renderer:
    def __init__(self):
        fmt = G.QSurfaceFormat()
        fmt.setVersion(2, 1)
        self.context = G.QOpenGLContext()
        self.context.setFormat(fmt)
        if not self.context.create():
            raise RuntimeError("Qt 无法建立 OpenGL 上下文")
        self.surface = G.QOffscreenSurface()
        self.surface.setFormat(self.context.format())
        self.surface.create()
        self.framebuffer = None
        self.size = None
        self.buffers = {}
        self._make_current()
        try:
            profile = O.QOpenGLVersionProfile()
            profile.setVersion(2, 0)
            if hasattr(self.context, "versionFunctions"):
                self.gl = self.context.versionFunctions(profile)
            else:
                self.gl = O.QOpenGLVersionFunctionsFactory.get(profile, self.context)
            if self.gl is None or not self.gl.initializeOpenGLFunctions():
                raise RuntimeError("Qt 无法初始化 OpenGL 2.0 函数")
            self.program = O.QOpenGLShaderProgram()
            shaders = ((O.QOpenGLShader.Vertex, VERTEX), (O.QOpenGLShader.Fragment, FRAGMENT))
            for stage, source in shaders:
                if not self.program.addShaderFromSourceCode(stage, source):
                    raise RuntimeError(self.program.log())
            if not self.program.link():
                raise RuntimeError(self.program.log())
            self.attributes = [self.program.attributeLocation(name) for name in ("point", "normal", "diffuse")]
            self._load_meshes()
        finally:
            self.context.doneCurrent()

    def _make_current(self):
        if not self.surface.isValid() or not self.context.makeCurrent(self.surface):
            raise RuntimeError("Qt 无法启用 Go2 渲染上下文")

    def _load_meshes(self):
        with np.load(DETAIL_MESH, allow_pickle=False) as meshes:
            for key in meshes.files:
                if not key.endswith("_vertices"):
                    continue
                name = key.removesuffix("_vertices")
                indices = meshes[f"{name}_indices"]
                data = meshes[key][indices].tobytes()
                buffer = O.QOpenGLBuffer()
                if not buffer.create() or not buffer.bind():
                    raise RuntimeError(f"无法上传 Go2 网格 {name}")
                buffer.allocate(data, len(data))
                buffer.release()
                self.buffers[name] = buffer, len(indices)

    def render(self, width, height, view_projection, visuals, frames):
        self._make_current()
        try:
            if self.size != (width, height):
                fmt = O.QOpenGLFramebufferObjectFormat()
                fmt.setAttachment(O.QOpenGLFramebufferObject.Depth)
                fmt.setInternalTextureFormat(GL_RGBA8)
                fmt.setSamples(4)
                framebuffer = O.QOpenGLFramebufferObject(width, height, fmt)
                if not framebuffer.isValid():
                    fmt.setSamples(0)
                    framebuffer = O.QOpenGLFramebufferObject(width, height, fmt)
                if not framebuffer.isValid():
                    raise RuntimeError("无法建立 Go2 深度缓冲区")
                self.framebuffer = framebuffer
                self.size = (width, height)
            if not self.framebuffer.bind():
                raise RuntimeError("无法绑定 Go2 深度缓冲区")
            self.gl.glViewport(0, 0, width, height)
            self.gl.glEnable(GL_DEPTH_TEST)
            self.gl.glClearColor(0, 0, 0, 0)
            self.gl.glClear(GL_CLEAR_COLOR_DEPTH)
            self.program.bind()
            self.program.setUniformValue("viewProjection", qt_matrix(view_projection))
            for visual in visuals:
                buffer, count = self.buffers[visual.mesh]
                placement = qt_matrix(frames[visual.link] @ visual.placement)
                self.program.setUniformValue("placement", placement)
                self.program.setUniformValue("normalPlacement", placement.normalMatrix())
                buffer.bind()
                for index, attribute in enumerate(self.attributes):
                    self.program.enableAttributeArray(attribute)
                    self.program.setAttributeBuffer(attribute, GL_FLOAT, 12 * index, 3, 36)
                self.gl.glDrawArrays(GL_TRIANGLES, 0, count)
            for attribute in self.attributes:
                self.program.disableAttributeArray(attribute)
            buffer.release()
            self.program.release()
            return self.framebuffer.toImage()
        finally:
            self.context.doneCurrent()


@lru_cache(maxsize=1)
def detail_renderer():
    if G.QGuiApplication.platformName() not in ("offscreen", "minimal"):
        try:
            return Go2Renderer()
        except (RuntimeError, OSError, ValueError, KeyError, BadZipFile, ImportError):
            return None
    return None
