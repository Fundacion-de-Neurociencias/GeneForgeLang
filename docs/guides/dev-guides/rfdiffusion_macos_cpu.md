# Guía — RFdiffusion sobre macOS (Apple Silicon, CPU)

**Estado:** Verificado el 2026-12-03
**Plataforma de referencia:** Mac Studio M4 Max (`Mac16,9`), arm64 nativo, macOS 26.5, 16 núcleos, 64 GB RAM
**Resultado esperado:** RFdiffusion generando backbones proteicos sin ninguna GPU NVIDIA

---

## Por qué esta guía existe

RFdiffusion se distribuye asumiendo CUDA. Su entorno oficial, `env/SE3nv.yml`, **no se puede crear en macOS**: fija `cudatoolkit=11.1`, que no existe para esta plataforma, y `pytorch=1.9` y `dgl-cuda11.1`, que no tienen compilación para arm64.

Montarlo sin GPU exige sustituir dependencias una a una y **parchear dos cosas del código**. Nada de eso está documentado en el repositorio original, y ninguno de los dos parches es opcional: sin ellos el proceso aborta antes de ejecutar una sola línea útil.

Si tienes una GPU NVIDIA, no uses esta guía. Sigue las instrucciones oficiales.

---

## Requisitos previos

- macOS sobre Apple Silicon (arm64)
- `miniforge` o `conda`/`mamba` instalado
- ~1 GB libre para los pesos del modelo
- Un entorno conda **dedicado**. No instales nada de esto en `base`, sobre todo en una máquina compartida.

---

## Paso 1 — Clonar el repositorio

```bash
git clone https://github.com/RosettaCommons/RFdiffusion.git
```

Trabaja siempre con rutas absolutas a partir de aquí. En el resto de la guía, `$RFD` es la carpeta del clon.

---

## Paso 2 — Crear el entorno con las dependencias sustituidas

Estas son las sustituciones frente al `env/SE3nv.yml` oficial, y el motivo de cada una:

| Original (CUDA) | Instalado (macOS/CPU) | Motivo |
|---|---|---|
| `python=3.9` | **3.10** | Es la versión para la que existe compilación de `dgl` en osx-arm64 |
| `pytorch=1.9` | **2.1.2** (`cpu_generic`) | PyTorch 1.9 no tiene compilación para arm64 |
| `cudatoolkit=11.1` | *(eliminado)* | No existe en macOS |
| `dgl-cuda11.1` | **dgl 1.1.3** (conda-forge) | La 1.0.2 que pide RFdiffusion no existe para arm64, ni siquiera en PyPI |
| — | `numpy 1.26.4` | Por debajo de 2.0: el código científico de esa época no es compatible con numpy 2 |

```bash
conda create -n rfdiff_cpu -c conda-forge \
    python=3.10 \
    pytorch=2.1.2 \
    dgl=1.1.3 \
    numpy=1.26.4 \
    hydra-core \
    pyrsistent \
    e3nn
```

El entorno se activa con **`conda activate`**. Si usas miniforge, `mamba activate` puede fallar con "Shell not initialized"; comparten los mismos entornos, así que usa `conda`.

### Dos cosas que conviene saber de este entorno

**`dgl` arrastra TensorFlow** (2.17) como dependencia en conda-forge. No se usa para nada, pero **no lo quites**: romperías `dgl`. Es también el origen del conflicto de OpenMP del paso 6.

**`dgl` sí tiene compilaciones nativas para osx-arm64** en conda-forge (1.1.3, 2.0.0, 2.1.0, 2.2.1, 2.3.0). Este era el riesgo que podía hacer imposible el proyecto entero, y está descartado.

---

## Paso 3 — Instalar SE3Transformer y RFdiffusion sin dependencias

```bash
conda activate rfdiff_cpu
cd $RFD/env/SE3Transformer
pip install --no-deps -e .
cd $RFD
pip install --no-deps -e .
```

`--no-deps` es deliberado. El `requirements.txt` de SE3Transformer viene de NVIDIA y pide `wandb==0.12.0`, `pynvml==11.0.0` y su propio `dllogger`: herramientas de monitorización de GPUs NVIDIA, inútiles aquí y que arrastran conflictos de versiones. Las dependencias que de verdad hacen falta ya están instaladas en el paso 2.

---

## Paso 4 — Parche NVTX (obligatorio)

Sin este parche la ejecución muere con:

```
RuntimeError: NVTX functions not installed. Are you sure you have a CUDA build?
```

**Cuatro ficheros** importan NVTX a nivel de módulo, bajo `$RFD/env/SE3Transformer/se3_transformer/`:

```
model/basis.py
model/layers/attention.py
model/layers/convolution.py
model/layers/norm.py
```

En cada uno hay una línea:

```python
from torch.cuda.nvtx import range as nvtx_range
```

Sustitúyela por:

```python
import torch as _torch_for_nvtx
if _torch_for_nvtx.cuda.is_available():
    from torch.cuda.nvtx import range as nvtx_range
else:
    from contextlib import contextmanager as _contextmanager

    @_contextmanager
    def nvtx_range(*args, **kwargs):
        yield
```

### Por qué este parche es inocuo

NVTX es **instrumentación de profiling** de NVIDIA: marca regiones del código para que las herramientas de análisis de rendimiento las identifiquen. No participa en ningún cálculo. El reemplazo es un gestor de contexto vacío, así que el comportamiento numérico es idéntico.

Esto importa: era razonable temer que el código tuviera llamadas `.cuda()` escritas a fuego, lo que habría exigido reescribir lógica real. No es el caso. **Las únicas dependencias duras de CUDA eran de profiling.**

### Advertencia si automatizas el parche

Si escribes un script de sustitución, **no es idempotente**: el texto antiguo es una subcadena del nuevo, así que ejecutarlo dos veces anida el bloque `if` dentro de sí mismo y produce un `SyntaxError`. Haz copia de seguridad (`.bak`) antes, y trátalo como de un solo uso.

---

## Paso 5 — Descargar los pesos

Las URLs oficiales están en el `README.md` del repo clonado. Para empezar basta uno:

- **`Base_ckpt.pt`** (~460 MB) — suficiente para modo `unconditional` y `scaffolding`
- **`Complex_base_ckpt.pt`** — necesario para modo `binder`

Colócalos en una carpeta propia y pásala con `inference.model_directory_path`.

---

## Paso 6 — Tolerar el OpenMP duplicado (obligatorio)

Sin esto el proceso aborta con `OMP Error #15`:

```bash
export KMP_DUPLICATE_LIB_OK=TRUE
```

PyTorch y el TensorFlow que arrastra `dgl` enlazan **cada uno su propia copia** de `libomp.dylib`. Cuando el proceso carga las dos, OpenMP detecta el duplicado y aborta. Esta variable le dice que siga adelante.

**Advertencia:** Intel documenta esta variable como insegura; su propia nota dice que puede provocar caídas o producir silenciosamente resultados incorrectos. En la práctica es el apaño estándar en el ecosistema conda/PyTorch y no se han observado problemas, pero **debe quedar registrado en la metodología** de cualquier trabajo que use estos resultados. La alternativa limpia sería un entorno sin TensorFlow, lo que hoy rompe `dgl`.

---

## Paso 7 — Prueba de humo

```bash
conda activate rfdiff_cpu
export KMP_DUPLICATE_LIB_OK=TRUE
cd $RFD
python scripts/run_inference.py \
    'contigmap.contigs=[20-20]' \
    inference.num_designs=1 \
    inference.model_directory_path=/ruta/a/los/pesos \
    inference.output_prefix=/ruta/de/salida/prueba
```

Las comillas simples alrededor de `contigs` son necesarias: los corchetes son metacaracteres del shell.

### Qué deberías ver

```
NO GPU DETECTED! Falling back to CPU
...
Timestep 50, input to next step: ...
...
Finished design in 0.42 minutes
```

El aviso `NO GPU DETECTED` es **normal y esperado**, no un error.

Sobre Apple Silicon, PyTorch reporta un dispositivo Metal (MPS) disponible. **RFdiffusion no lo puede usar**: todo va por CPU. Si una herramienta te dice que tienes GPU, no te confundas — para este modelo no la tienes.

### Salida generada

| Fichero | Contenido |
|---|---|
| `*.pdb` | El backbone: 4 átomos por residuo (N, CA, C, O), todos marcados `GLY` |
| `*.trb` | Metadatos binarios: configuración, mapeo de contigs, residuos fijos |
| `traj/` | Trayectoria completa del proceso de difusión |

Que todos los residuos sean `GLY` **no es un error**. RFdiffusion diseña formas, no secuencias; la glicina es el marcador neutro porque es el único aminoácido sin cadena lateral. La secuencia la asigna después ProteinMPNN.

El factor B de las columnas del PDB viene a `0.00`: RFdiffusion no reporta confianza por residuo. El pLDDT se obtiene más adelante, al validar con AlphaFold2 o ESMFold.

---

## Rendimiento medido en CPU

Mac Studio M4 Max, 16 núcleos, 50 timesteps de difusión, un diseño:

| Longitud | Tiempo | Por timestep |
|---|---|---|
| 20 residuos | ~25 s | ~0,5 s |
| 50 residuos | ~58 s | ~1,16 s |

Entre esos dos puntos el escalado es **casi lineal** (longitud ×2,5 → tiempo ×2,3), mejor de lo que cabría esperar del coste cuadrático de la atención. Es previsible que la linealidad se rompa a longitudes mayores.

El **coste de arranque es despreciable**: tres diseños de 50 residuos en una sola invocación tardaron 176 s, y los tres diseños individuales suman ~175 s. Cargar el modelo apenas cuesta. Consecuencia práctica: lanzar N invocaciones de un diseño cada una no es más caro que una invocación de N diseños, así que se puede elegir la opción más robusta ante fallos.

---

## Problemas conocidos

| Síntoma | Causa | Solución |
|---|---|---|
| `RuntimeError: NVTX functions not installed` | Import de profiling CUDA a nivel de módulo | Paso 4 |
| `OMP Error #15` | PyTorch y TensorFlow con su propio `libomp` | Paso 6 |
| `SyntaxError` en `basis.py` tras parchear | Script de parcheo ejecutado dos veces | Restaurar del `.bak` y parchear una sola vez |
| `mamba activate` → "Shell not initialized" | Shell sin inicializar para mamba | Usar `conda activate` |
| `dgl` avisa de que no hay backend | Falta `DGLBACKEND` | `export DGLBACKEND=pytorch` |
| `arch: Can't find # in PATH` | Comentarios `#` al final de línea en zsh | Poner los comentarios en su propia línea |
| El entorno no es el que crees | Se ejecutó desde `base` | Comprobar que el prompt muestra el entorno correcto |

---

## Pendiente

- **Exportar el entorno exacto.** Las versiones de esta guía están verificadas, pero la invocación de `conda create` es una reconstrucción. Para reproducibilidad estricta conviene generar el fichero real desde la máquina que funciona:

  ```bash
  conda env export -n rfdiff_cpu > environment_macos_cpu.yml
  ```

- **Caracterizar longitudes mayores** (100, 150 residuos) para localizar dónde se rompe el escalado lineal.
- **Automatizar los pasos 4 y 6** desde el plugin de GFL, para que el usuario final no tenga que conocerlos.
