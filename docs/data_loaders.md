# Data Loaders

You set the signal names on the project, in the **Create Project** or **Edit Project** dialog. Each sample in the project uses the same signal names. The sections below show the signal names that each data loader accepts.

## Tabular

This data loader will load local tabular data files (e.g., CSV, parquet, etc.) using [pandas](https://pandas.pydata.org/). The data files must be accessible at the path provided. The column names will be used as the names for the signal names.

**Signal names:** Use the column names in the file, for example `ip, dalpha`. If you do not specify signal names, the data loader loads all columns.

## UDA

This data loader uses [UDA](https://ukaea.github.io/UDA/) to access MAST and MAST-U data. In order for this data loader to work, you must be connected to a machine with access to one of the UDA servers. Additionally, you will need to configure the following environment variables on your system:

```bash
export UDA_HOST="uda2.mast.l"
export UDA_META_PLUGINNAME="MASTU_DB"
export UDA_METANEW_PLUGINNAME="MAST_DB"
```

**Signal names:** Use UDA signal names or aliases, for example `ip, ANE_DENSITY`. All signals in a sample must be the same type of data. Use only time series signals or only 2D profile signals. Do not mix them.

**Auto-add new shots:** Supported. The data loader gets the latest MAST-U shot number from UDA.

## UDA Camera
This data loader uses [UDA](https://ukaea.github.io/UDA/) to access camera data from MAST and MAST-U. In order for this data loader to work, you must be connected to a machine with access to one of the UDA servers as above.

**Signal names:** Use exactly one camera signal name, for example `rba`. This field is required.

**Auto-add new shots:** Supported, the same as the UDA data loader.

## SAL
This data loader uses [SAL](https://data.jet.uk/guides/sal/python_client.html) to access data from the JET data centre. In order for this data loader to work, you must be connected to a machine with access to the JDC or connected to the JDC VPN. Furthermore, you must have configured a local authentication details file at `~/.sal/credentials`, with contents looking the the following:

```ini
[https://sal.jetdata.eu]
user=<your-username>
password=<your-password>
```

**Signal names:** Use the SAL path that follows `pulse/<shot_id>/`, for example `ppf/signal/jetppf/magn/ipla`. The data loader adds the `pulse/<shot_id>/` prefix.

**Auto-add new shots:** Supported. The data loader lists the pulses under `/pulse` and uses the highest pulse number.

## FAIR MAST
This data loader access data from the [FAIR MAST](https://mastapp.site) project.

**Signal names:** Use the `<group>/<variable>` path of the signal in the Level 2 shot file, for example `magnetics/ip`.

## Image
This data loader will load PNG or JPEG image files stored locally on your computer. For each sample, it expects a directory named after the sample's shot ID, which contains a series of image files named `<frame_number>.<png/jpeg>`.

**Signal names:** This data loader does not use signal names.

## Image Array
This data loader will load Numpy files (`.npy` / `.npz`) and display them as images. It expects a set of numpy files named `<shot_id>.<npy/npz>`, and each file should either contain:

* A 3D array, with dimensions of: frame x height x width, or
* A 4D array, with dimensions of: frame x height x width x RGB

Values will be linearly scaled to be between 1-255 if required. If using a `.npz` file containing more than one named array, you should specify a `signal_name` which is the name of the array to use.

**Signal names:** Use the name of one array in the `.npz` file, for example `frames`. If the file contains only one array, do not specify a signal name.

## DEFUSE
This data loader loads time series signals from DEFUSE HDF5 output files (`.h5`) on your local disk. It expects one file for each shot. The file name must end with the shot ID, for example `MASTUno48264.h5`.

The data loader reads the signals in the `SIG` group of the file. Each signal is in a group named `<name>_v<version>`, which contains a `signal` dataset and a `time` dataset. The data loader ignores groups that do not contain these two datasets. It does not load the DEFUSE detection results in the `objDIS` group.

**Signal names:** Use the DEFUSE signal names, for example `IPLA, ZMAG, SXR`. A name without a version loads the latest version of that signal. For example, if the file contains `ZMAG_v1` and `ZMAG_v2`, then `ZMAG` loads `ZMAG_v2`. To load a specific version, use the full name, for example `ZMAG_v1`. If you do not specify signal names, the data loader loads the latest version of all signals.

Some DEFUSE signals contain millions of samples. Set **Min Time Step** in the project to make sure that these signals load quickly.
