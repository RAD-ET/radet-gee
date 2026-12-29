# RADET - gee

[![Python 3.11+](https://img.shields.io/badge/python-3.11+-blue.svg)](https://www.python.org/downloads/)
[![License](https://img.shields.io/badge/License-Apache%202.0-green)](LICENSE)
[![GEE](https://img.shields.io/badge/Google%20Earth%20Engine-4285F4?logo=google-earth&logoColor=white)](https://earthengine.google.com/)
[![Release](https://img.shields.io/badge/Release-v0.1.0-blue)](https://github.com/RAD-ET/radet-gee/releases)
[![Paper DOI](https://img.shields.io/badge/Paper-10.1016%2Fj.rse.2026.115510-orange)](https://doi.org/10.1016/j.rse.2026.115510)
[![Zenodo DOI](https://zenodo.org/badge/DOI/10.5281/zenodo.18225224.svg)](https://doi.org/10.5281/zenodo.18225224)

**WARNING:** This code is in development and may change without notice.

This repository provides a Google Earth Engine (Python API) implementation of the **RADET model (Radiation Advection Diffusivity-independent Evapotranspiration)** for estimating actual evapotranspiration (ET). RADET estimates ET based on the Diffusivity-Independent Flux hypothesis and conditionally incorporates Penman’s aerodynamic term when and where advection is expected to be significant ([Kim et al., 2026](https://doi.org/10.1016/j.rse.2026.115510)). The RADET-GEE implementation here is designed to be consistent with the OpenET Python pipeline to facilitate interoperability and integration within existing workflows.

**Version note:** RADET v0.1.0 corresponds to the version used in the RSE publication: [Kim et al., 2026](https://doi.org/10.1016/j.rse.2026.115510)

## How to Cite

If you use RADET in your work, please cite the paper:

> Kim, Y., Huntington, J. L., Comini de Andrade, B., Johnson, M. S., Volk, J. M., Majumdar, S., Morton, C., & ReVelle, P. (2026). Thermodynamically constrained surface energy balance using medium-resolution remote sensing for efficient evapotranspiration mapping. *Remote Sensing of Environment*, 344, 115510. https://doi.org/10.1016/j.rse.2026.115510

<details>
<summary>BibTeX</summary>

```bibtex
@article{kim2026radet,
  title   = {Thermodynamically constrained surface energy balance using medium-resolution remote sensing for efficient evapotranspiration mapping},
  author  = {Kim, Y. and Huntington, J. L. and Comini de Andrade, B. and Johnson, M. S. and Volk, J. M. and Majumdar, S. and Morton, C. and ReVelle, P.},
  journal = {Remote Sensing of Environment},
  volume  = {344},
  pages   = {115510},
  year    = {2026},
  doi     = {10.1016/j.rse.2026.115510}
}
```

</details>

You can also cite the software release via the [Zenodo DOI](https://doi.org/10.5281/zenodo.18225224).

## Model Design

The primary component of the RADET model is the Image() class. The Image class can be used to compute a single ET image from a single input image.  The Image class should generally be instantiated from an Earth Engine Landsat image using the collection specific methods listed below.  ET image collections can be built by computing ET in a function that is mapped over a collection of input images. 

### Daytime and nighttime soil heat flux (unreleased)

To improve the representation of daily soil heat flux (`G`), soil net radiation (`Rns`) is partitioned into daytime and nighttime contributions. The daytime coefficient retains the existing value of **0.35**, following the soil heat flux parameterization of Norman et al. (1995). For nighttime, RADET adopts **0.75**, informed by the bare-sand nighttime fraction of **0.761** reported by Voortman et al. (2015, Table 5). The adopted value is a model parameter choice based on that result, rather than a universal coefficient reported for all surfaces.

```text
Rns_night = min(Rns_night_raw, 0)
Rns_day = Rns - Rns_night
G_daytime = 0.35 * Rns_day
G_night = 0.75 * Rns_night
G = G_daytime + G_night
AEs = Rns - G
```

Nighttime soil net radiation is estimated from net longwave radiation using minimum land surface temperature, longwave transmissivity, and night length. Both incoming and emitted longwave radiation use the [ASCE-EWRI (2005, Eq. 17)](https://content.mesonet.org/mesonet/site_files/ASCE_Evapotranspiration_Formula.pdf#page=30) Stefan-Boltzmann constant (`4.901e-9 MJ m-2 d-1 K-4`). The model multiplies the daily-equivalent net longwave rate by longwave transmissivity and the nighttime fraction of the day, `(24 - daylength) / 24`. The model caps nighttime soil net radiation at zero before computing the daytime residual. Since daily soil net radiation is nonnegative, daytime soil heat flux is nonnegative and nighttime soil heat flux is nonpositive.

This formulation replaces `G = 0.35 * Rns - 1.5` and changes the resulting ET estimates. It is an unreleased model revision for collaborator review, separate from the published v0.1.0 formulation. The 0.35 daytime coefficient is applied here to the daytime-integrated soil net radiation.

## Input Collections

RADET can currently be computed for Landsat Collection 2 Level 2 (SR/ST) images from the following Earth Engine image collections:

 * LANDSAT/LT05/C02/T1_L2
 * LANDSAT/LE07/C02/T1_L2
 * LANDSAT/LC08/C02/T1_L2
 * LANDSAT/LC09/C02/T1_L2

### Landsat Collection 2 SR/ST Input Image

To instantiate the class for a Landsat Collection 2 SR/ST image, use the Image.from_landsat_c2_sr method.

The input Landsat image must have the following bands and properties:

| SPACECRAFT_ID | Band Names |
|---------------|------------|
| LANDSAT_5 | SR_B1, SR_B2, SR_B3, SR_B4, SR_B5, SR_B7, ST_B6, ST_EMIS, QA_PIXEL |
| LANDSAT_7 | SR_B1, SR_B2, SR_B3, SR_B4, SR_B5, SR_B7, ST_B6, ST_EMIS, QA_PIXEL |
| LANDSAT_8 | SR_B1, SR_B2, SR_B3, SR_B4, SR_B5, SR_B6, SR_B7, ST_B10, ST_EMIS, QA_PIXEL |
| LANDSAT_9 | SR_B1, SR_B2, SR_B3, SR_B4, SR_B5, SR_B6, SR_B7, ST_B10, ST_EMIS, QA_PIXEL |

| Property          | Description |
|-------------------|-------------|
| `system:index`    | - Landsat Scene ID<br>- Must be in Earth Engine format (e.g. `LC08_044033_20170716`) |
| `system:time_start` | Image datetime in milliseconds since 1970 |
| `SPACECRAFT_ID`   | - Used to determine Landsat sensor type<br>- Must be one of: `LANDSAT_5`, `LANDSAT_7`, `LANDSAT_8`, `LANDSAT_9` |

#### Cross-sensor correction for LAI

`cross_sensor_correct` defaults to `True`. To reproduce the original uncorrected
indices, set `cross_sensor_correct=False` in `Image.from_landsat_c2_sr` or
`Image.from_image_id`, or pass `model_args={"cross_sensor_correct": False}` to `Collection`.

When enabled, RADET converts Landsat 4/5 TM and Landsat 7 ETM+ EVI2 and NDMI
to the Landsat 8 OLI scale for LAI estimation. It applies separate cubic fits
to raw EVI2 and NDMI before clipping EVI2 and scaling NDMI. Landsat 8/9
inputs are unchanged. All sensors retain their native reflectance for Liang
albedo, NDVI, and NDWI. LST, emissivity, and QA processing are unchanged.

We chose OLI as the reference to preserve the Landsat 8/9 ET estimates used
in our Great Basin water balance analysis and the spatial patterns we reviewed
during model development.

Correcting individual reflectance bands can overestimate LAI in sparse
vegetation. In 39,018 held-out Nevada shrubland pairs, correcting EVI2 and
NDMI directly reduced mean LAI bias relative to OLI-derived LAI from +0.057
with band-level correction to +0.008.

For each raw TM/ETM+ index `x`, the OLI-equivalent index is
`y = b0 + b1*x + b2*x^2 + b3*x^3`. Coefficients are rounded here.
[landsat.py](radet/landsat.py) stores the full precision values.

| Index | b0 | b1 | b2 | b3 |
|---|---:|---:|---:|---:|
| EVI2 | 0.012240732 | 1.154909399 | -0.326123713 | 0.106325920 |
| NDMI | 0.018237259 | 1.024560403 | 0.172219352 | -0.802646978 |

Following the methodology of [Jensen et al. (2026)](https://doi.org/10.1088/1748-9326/aec6b3),
we independently developed third-order polynomial regressions for EVI2 and NDMI
using their [paired Landsat 7/8 calibration dataset](https://doi.org/10.5281/zenodo.22033662).
We fitted the coefficients by ordinary least squares using 3,286,393 paired
Collection 2 surface reflectance observations
with `split < 0.7` and nonmissing NLCD and Level I ecoregion labels.
Applying ETM+ fits to TM assumes comparable index responses. The calibration
covers the CONUS growing season. Use caution outside that domain.
Before applying the NDMI cubic, RADET clamps raw NDMI to
`[-0.584686, 0.727728]` to keep the correction on the increasing portion of the curve.

See the [RADET harmonization analysis](https://github.com/RAD-ET/radet-analysis/tree/main/analysis/landsat_harmonization)
for the fitting scripts, validation results, and instructions to reproduce the EVI2 and NDMI regressions.

### Model Output

The primary output of the RADET model is the actual ET (ETa) in millimeters.

### Examples

The `examples/` folder contains the following:

- [radet_single_image.ipynb](examples/radet_single_image.ipynb) — Compute RADET for a single Landsat image
- [radet_collection_interpolate.ipynb](examples/radet_collection_interpolate.ipynb) — Build a RADET image collection and interpolate

## Project Structure

```
radet-gee/
├── radet/
│   ├── __init__.py
│   ├── collection.py      # ET image collection builder
│   ├── image.py           # Core Image class for single ET computation
│   ├── interpolate.py     # Temporal interpolation utilities
│   ├── landsat.py         # Landsat-specific preprocessing
│   ├── meteorology.py     # Meteorology-specific preprocessing
│   ├── model.py           # RADET model implementation
│   └── utils.py           # Helper functions
├── examples/
│   ├── README.md
│   ├── radet_single_image.ipynb
│   └── radet_collection_interpolate.ipynb
├── .gitignore
├── LICENSE
└── README.md
```

## Dependencies

- [earthengine-api](https://github.com/google/earthengine-api) # main RADET model dependency
- [openet-core](https://pypi.org/project/openet-core/) # main RADET model dependency
- [openet-refet-gee](https://pypi.org/project/openet-refet-gee/) # main RADET model dependency
- [pandas](https://pypi.org/project/pandas/) # For example notebooks (optional)
- [notebook](https://pypi.org/project/notebook/) # For example notebooks (optional)

## Installation

### 1. Download and Install Anaconda/Miniconda

Either [Anaconda](https://www.anaconda.com/products/individual) or [Miniconda](https://docs.conda.io/en/latest/miniconda.html) is required for managing Python packages (Python >= 3.11 recommended).

**Windows users:** After installation, open Anaconda Prompt and run `conda init powershell` to add conda to PowerShell.

**Linux/Mac users:** Ensure conda is added to your PATH (typically automatic). Restart your shell if needed.

Update conda: `conda update conda`

### 2. Create the Conda Environment

Create and activate a new conda environment:

```bash
conda create -y -n radet python=3.12
conda activate radet
```

Navigate to the `radet-gee` directory and install the package:

```bash
cd /path/to/radet-gee
```

**Option A** — Install the core RADET model only:
```bash
pip install -e .
```

**Option B** — Install with notebook dependencies (includes `pandas`):
```bash
pip install -e .[notebooks]
```

> **Note:** Use Option B if you plan to run the [example notebooks](examples/).

### Google Earth Engine Authentication

This project uses the Google Earth Engine (GEE) Python API for geospatial data extraction.

1. Install [Google Cloud CLI](https://cloud.google.com/sdk/docs/install-sdk)
2. Create a GCloud project (e.g., `gee-radet`) with GEE API enabled at https://console.cloud.google.com/
3. Configure the project:
   ```bash
   gcloud config set project gee-radet
   gcloud auth application-default set-quota-project gee-radet  # if prompted
   earthengine authenticate
   ```

See the [Earth Engine Python installation guide](https://developers.google.com/earth-engine/guides/python_install) for details.

## Related Repositories

- [radet-analysis](https://github.com/DRI-RAD/radet-analysis) — Analysis and evaluation workflows for RADET

## References

Kim, Y., Huntington, J. L., Comini de Andrade, B., Johnson, M. S., Volk, J. M., Majumdar, S., Morton, C., & ReVelle, P. (2026). Thermodynamically constrained surface energy balance using medium-resolution remote sensing for efficient evapotranspiration mapping. *Remote Sensing of Environment*, 344, 115510. https://doi.org/10.1016/j.rse.2026.115510

Norman, J. M., Kustas, W. P., & Humes, K. S. (1995). Source approach for estimating soil and vegetation energy fluxes in observations of directional radiometric surface temperature. *Agricultural and Forest Meteorology*, 77(3-4), 263-293. https://doi.org/10.1016/0168-1923(95)02265-Y

Voortman, B. R., Bartholomeus, R. P., van der Zee, S. E. A. T. M., Bierkens, M. F. P., & Witte, J. P. M. (2015). Quantifying energy and water fluxes in dry dune ecosystems of the Netherlands. *Hydrology and Earth System Sciences*, 19, 3787-3805. https://doi.org/10.5194/hess-19-3787-2015
