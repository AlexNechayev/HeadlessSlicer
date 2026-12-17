/** three.js scene of the model viewer (HS-29). Loaded lazily; keep all `three` imports here. */
import {
  AmbientLight,
  BoxGeometry,
  BufferAttribute,
  BufferGeometry,
  Color,
  DirectionalLight,
  EdgesGeometry,
  GridHelper,
  Group,
  LineBasicMaterial,
  LineSegments,
  Mesh,
  MeshStandardMaterial,
  Object3D,
  PerspectiveCamera,
  PlaneGeometry,
  Scene,
  Vector3,
  WebGLRenderer,
  MeshBasicMaterial,
} from 'three'
import { OrbitControls } from 'three/examples/jsm/controls/OrbitControls.js'
import { OBJLoader } from 'three/examples/jsm/loaders/OBJLoader.js'
import { STLLoader } from 'three/examples/jsm/loaders/STLLoader.js'
import { ThreeMFLoader } from 'three/examples/jsm/loaders/3MFLoader.js'
import {
  boundsOf,
  clusterSimplify,
  detailPlan,
  placement,
  type Bed,
  type ModelKind,
} from './modelViewer'

export interface SceneInfo {
  triangles: number
  /** Triangles actually drawn (0 when only the bounding box is shown). */
  shown: number
  plan: 'full' | 'simplify' | 'skip'
}

export interface SceneHandle {
  info: SceneInfo
  reset(): void
  dispose(): void
}

const MAX_PIXEL_RATIO = 2

/** World-space triangle soup (9 floats per triangle) of everything the loader produced. */
function soupOf(obj: Object3D | BufferGeometry): Float32Array {
  const parts: Float32Array[] = []
  const add = (g: BufferGeometry, m?: Mesh) => {
    const flat = g.index ? g.toNonIndexed() : g
    const pos = flat.getAttribute('position')
    const out = new Float32Array(pos.count * 3)
    const v = new Vector3()
    for (let i = 0; i < pos.count; i++) {
      v.fromBufferAttribute(pos, i)
      if (m) v.applyMatrix4(m.matrixWorld)
      out.set([v.x, v.y, v.z], i * 3)
    }
    if (flat !== g) flat.dispose()
    parts.push(out.subarray(0, Math.floor(out.length / 9) * 9))
  }
  if (obj instanceof BufferGeometry) add(obj)
  else {
    obj.updateMatrixWorld(true)
    obj.traverse((o) => {
      if ((o as Mesh).isMesh) add((o as Mesh).geometry, o as Mesh)
    })
  }
  const all = new Float32Array(parts.reduce((n, p) => n + p.length, 0))
  let at = 0
  for (const p of parts) {
    all.set(p, at)
    at += p.length
  }
  return all
}

function parse(kind: ModelKind, buf: ArrayBuffer): Float32Array {
  if (kind === 'stl') {
    const g = new STLLoader().parse(buf)
    const soup = soupOf(g)
    g.dispose()
    return soup
  }
  if (kind === 'obj') return soupOf(new OBJLoader().parse(new TextDecoder().decode(buf)))
  return soupOf(new ThreeMFLoader().parse(buf))
}

export interface SceneOptions {
  bed: Bed
  kind: ModelKind
  data: ArrayBuffer
}

export function createScene(host: HTMLElement, opts: SceneOptions): SceneHandle {
  const { bed, kind } = opts
  let soup = parse(kind, opts.data)
  const triangles = Math.floor(soup.length / 9)
  if (triangles === 0) throw new Error('The model has no triangles.')
  const plan = detailPlan(triangles)
  const bounds = boundsOf(soup)
  // A 3MF carries its own placement on the plate; STL and OBJ are centred on the bed.
  const move = placement(bounds, bed, kind === '3mf')
  if (plan === 'simplify') soup = clusterSimplify(soup)

  const scene = new Scene()
  scene.background = new Color(0xf2f2f7)
  scene.up.set(0, 0, 1)
  const root = new Group()
  scene.add(root)

  const disposables: { dispose(): void }[] = []
  const track = <T extends { dispose(): void }>(d: T): T => (disposables.push(d), d)

  // Bed: a plate with a grid, spanning x0..x0+width, y0..y0+depth at z = 0.
  const plate = new Mesh(
    track(new PlaneGeometry(bed.width, bed.depth)),
    track(new MeshBasicMaterial({ color: 0xdcdce2 })),
  )
  plate.position.set(bed.x0 + bed.width / 2, bed.y0 + bed.depth / 2, -0.05)
  root.add(plate)
  const grid = new GridHelper(
    Math.max(bed.width, bed.depth),
    Math.round(Math.max(bed.width, bed.depth) / 10),
    0x8e8e93,
    0xb8b8bf,
  )
  grid.rotation.x = Math.PI / 2
  grid.position.set(bed.x0 + bed.width / 2, bed.y0 + bed.depth / 2, 0)
  track(grid.geometry)
  track(grid.material as LineBasicMaterial)
  root.add(grid)

  const object = new Group()
  object.position.set(move.dx, move.dy, move.dz)
  root.add(object)
  let shown = 0
  if (plan === 'skip') {
    const box = new BoxGeometry(
      bounds.max[0] - bounds.min[0],
      bounds.max[1] - bounds.min[1],
      bounds.max[2] - bounds.min[2],
    )
    box.translate(
      (bounds.max[0] + bounds.min[0]) / 2,
      (bounds.max[1] + bounds.min[1]) / 2,
      (bounds.max[2] + bounds.min[2]) / 2,
    )
    const edges = track(new EdgesGeometry(track(box)))
    object.add(new LineSegments(edges, track(new LineBasicMaterial({ color: 0xf26b1d }))))
  } else {
    const geometry = track(new BufferGeometry())
    geometry.setAttribute('position', new BufferAttribute(soup, 3))
    geometry.computeVertexNormals()
    shown = soup.length / 9
    object.add(
      new Mesh(
        geometry,
        track(new MeshStandardMaterial({ color: 0xf26b1d, roughness: 0.6, metalness: 0.05 })),
      ),
    )
  }

  scene.add(new AmbientLight(0xffffff, 1.2))
  const sun = new DirectionalLight(0xffffff, 2.2)
  sun.position.set(bed.width, -bed.depth, Math.max(bed.width, bed.depth))
  scene.add(sun)
  const fill = new DirectionalLight(0xffffff, 0.8)
  fill.position.set(-bed.width, bed.depth, bed.width / 2)
  scene.add(fill)

  const reach = Math.max(bed.width, bed.depth)
  const camera = new PerspectiveCamera(40, 1, reach / 100, reach * 20)
  camera.up.set(0, 0, 1)
  const center = new Vector3(bed.x0 + bed.width / 2, bed.y0 + bed.depth / 2, 0)

  const renderer = new WebGLRenderer({ antialias: plan === 'full', powerPreference: 'default' })
  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, MAX_PIXEL_RATIO))
  const canvas = renderer.domElement
  canvas.style.cssText = 'display:block;width:100%;height:100%;touch-action:none'
  host.appendChild(canvas)

  const controls = new OrbitControls(camera, canvas)
  controls.enableDamping = false // damping needs a continuous loop; we render on demand
  controls.screenSpacePanning = true
  controls.maxPolarAngle = Math.PI * 0.55
  controls.minDistance = reach * 0.1
  controls.maxDistance = reach * 8

  let frame = 0
  let disposed = false
  const draw = () => {
    frame = 0
    if (!disposed) renderer.render(scene, camera)
  }
  const render = () => {
    if (!frame && !disposed) frame = requestAnimationFrame(draw)
  }

  const reset = () => {
    camera.position.set(center.x, center.y - reach * 1.45, reach * 1.15)
    controls.target.copy(center)
    controls.update()
    render()
  }

  const resize = () => {
    const w = Math.max(1, host.clientWidth)
    const h = Math.max(1, host.clientHeight)
    renderer.setSize(w, h, false)
    camera.aspect = w / h
    camera.updateProjectionMatrix()
    render()
  }
  const observer = new ResizeObserver(resize)
  observer.observe(host)
  controls.addEventListener('change', render)
  resize()
  reset()

  return {
    info: { triangles, shown, plan },
    reset,
    dispose() {
      disposed = true
      if (frame) cancelAnimationFrame(frame)
      observer.disconnect()
      controls.removeEventListener('change', render)
      controls.dispose()
      for (const d of disposables) d.dispose()
      renderer.dispose()
      renderer.forceContextLoss()
      canvas.remove()
    },
  }
}
