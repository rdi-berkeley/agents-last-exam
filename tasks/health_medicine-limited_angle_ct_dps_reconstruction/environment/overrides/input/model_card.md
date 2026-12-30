# Model card: `ddpm_CT.pth`

Canonical benchmark-facing summary of the staged DDPM checkpoint for limited-angle CT reconstruction.

- File: `ddpm_CT.pth`
- Solver-visible path: `input/ddpm_CT.pth`
- Checkpoint type: PyTorch `state_dict`
- Image domain: single-slice CT attenuation image, output shape `(512, 512)`
- Normalization: divide attenuation-domain images by `0.04` before passing them to the diffusion model, and multiply the final sampled image back by `0.04`

## Architecture

Instantiate `diffusers.UNet2DModel` with:

```python
UNET_CONFIG = {
    "sample_size": 512,
    "in_channels": 1,
    "out_channels": 1,
    "layers_per_block": 1,
    "block_out_channels": (16, 32, 64, 128, 256, 512, 512),
    "down_block_types": (
        "DownBlock2D", "DownBlock2D", "DownBlock2D", "DownBlock2D",
        "DownBlock2D", "DownBlock2D", "DownBlock2D",
    ),
    "up_block_types": (
        "UpBlock2D", "UpBlock2D", "UpBlock2D", "UpBlock2D",
        "UpBlock2D", "UpBlock2D", "UpBlock2D",
    ),
    "norm_num_groups": 1,
}
```

## Noise Schedule

Use `diffusers.DDPMScheduler` with:

```python
SCHEDULER_CONFIG = {
    "beta_start": 1e-4,
    "beta_end": 2e-2,
    "clip_sample": 10.0,
    "num_train_timesteps": 1000,
}
```

## Runtime Contract For This Benchmark

- `python` (Python 3.12) has the runtime installed: PyTorch 2.11.0 (CPU), diffusers 0.37.1,
  huggingface-hub 0.34.4, safetensors 0.6.2, NumPy 1.26.4, and LEAP (`leapctype`, `leaptorch`).

## Minimal Loader Sketch

```python
from diffusers import DDPMScheduler, UNet2DModel
import torch

model = UNet2DModel(**UNET_CONFIG)
state = torch.load("input/ddpm_CT.pth", map_location="cpu")
model.load_state_dict(state)
model.eval()

scheduler = DDPMScheduler(**SCHEDULER_CONFIG)
```

The checkpoint is CPU-loadable on this machine. Do not rename the staged file.
