from pathlib import Path
from shutil import copy
import os

def create_mohid_folder_structure(config: dict, model: dict) -> None:
    """Create the directory structure required by a MOHID model.

    Create shared general data directories and model-specific directories
    based on the active MOHID module. Existing directories are preserved.

    Parameters
    ----------
    config : dict
        Configuration dictionary containing the active MOHID module
        and its corresponding main directory path.
    model : dict
        Model configuration dictionary containing the model's relative
        directory path under the 'PATH' key.

    Returns
    -------
    None

    Raises
    ------
    ValueError
        If neither MOHID_WATER nor MOHID_LAND is enabled.
    KeyError
        If a required configuration key is missing.
    OSError
        If a directory cannot be created due to filesystem errors.
    """
    modules = config["ART"]["MODULE"]

    if modules["MOHID_WATER"]:
        main_path = Path(config["MOHID_WATER"]["MAIN_PATH"])
    elif modules["MOHID_LAND"]:
        main_path = Path(config["MOHID_LAND"]["MAIN_PATH"])
    else:
        raise ValueError("No active MOHID module found.")

    model_path = main_path / model["PATH"]

    directories = [
        main_path / "GeneralData" / "Bathymetry",
        main_path / "GeneralData" / "BoundaryConditions",
        main_path / "GeneralData" / "TimeSeries",
        model_path / "res" / "Run1",
        model_path / "data",
        model_path / "exe",
    ]

    for directory in directories:
        directory.mkdir(parents=True, exist_ok=True)

def copy_files(files, destination: Path, label, logger):
    """ Copies files into destination, creating it if needed. Nothing is done (no folder created) if files is empty. """
    if len(files) == 0:
        return
    if not os.path.isdir(destination):
        os.makedirs(destination)
    for file in files:
        file_destination = destination / os.path.split(file)[1]
        logger.info(f"{label}: Copying {file} to {file_destination}")
        copy(file, file_destination)
