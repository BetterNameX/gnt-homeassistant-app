# Zendo for Home Assistant

[![Marketplace](https://img.shields.io/badge/Marketplace-Default-41BDF5.svg)](https://www.home-assistant.io/integrations/marketplace/)

Control Home Assistant from a floor plan with [Zendo](https://myzendo.com).

## Installation

### Marketplace (Recommended)

On Home Assistant 2026.11 or newer:

1. Go to **Settings** > **Marketplace**.
2. Search for **Zendo**, select it, then select **Install**.
3. Follow the setup flow that opens. If you close it, see [Configuration](#configuration).

### HACS

On Home Assistant 2026.10 or older, which has no Marketplace, use [HACS](https://www.hacs.xyz/docs/use/) (Home Assistant Community Store):

1. Open HACS in your Home Assistant instance.
2. Search for **Zendo** and download it.
3. Restart Home Assistant.

### Manual

1. Copy the `custom_components/zendo` folder into your Home Assistant `config/custom_components/` directory.
2. Restart Home Assistant.

## Configuration

1. Go to **Settings** > **Devices & services** > **Add integration**.
2. Search for **Zendo** and follow the setup flow.
3. Download the Zendo app from [myzendo.com/download](https://myzendo.com/download).
