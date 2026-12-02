import concurrent.futures
import os

import pytest
import pathlib
import hashlib
import sys
import numpy as np
import pandas as pd
import SimpleITK as sitk

# Add the script source directory to the path so that we can import
sys.path.append(str(pathlib.Path(__file__).parent.parent.absolute() / "Python/scripts"))

from characterize_data import (
    characterize_data,
    _set_single_thread,
    image_to_thumbnail,
    inspect_single_file,
)


class TestScripts:
    def setup_method(self):
        # Path to testing data is expected in the following location:
        self.data_path = pathlib.Path(__file__).parent.parent.absolute() / "Data"

    def files_md5(self, ascii_file_list, binary_file_list):
        """
        Compute a single/combined md5 hash for a list of ascii and binary files.
        We can't read all files as binary because of platform specific differences in
        ascii files. For ascii files we need to open in text mode and use the read() method which
        to quote the documentation:
        In text mode, the default when reading is to convert platform-specific line endings (\n on Unix, \r\n on
        Windows) to just \n.

        This ensures that we get the same md5 hash on all platforms. If we opened the text files as binary the hashes
        become platform dependent (\r\n vs. \n).
        """
        md5 = hashlib.md5()
        for file_name in ascii_file_list:
            with open(file_name, "r") as fp:
                file_contents = fp.read()
                md5.update(file_contents.encode("utf-8"))
        for file_name in binary_file_list:
            with open(file_name, "rb") as fp:
                file_contents = fp.read()
                md5.update(file_contents)
        return md5.hexdigest()

    @pytest.mark.parametrize(
        "output_file, analysis_type, user_configuration, result_md5hash",
        [
            (
                "per_file_data_characteristics.csv",
                "per_file",
                "characterize_data_user_defaults.json",
                "39ef6b5dcbb2c0572ec241954af5c48c",
            ),
            (
                "per_series_data_characteristics.csv",
                "per_series",
                "characterize_data_user_defaults.json",
                "2707f4fba58ffe1384d3fc1e400936ff",
            ),
        ],
    )
    def test_characterize_data(
        self, output_file, analysis_type, user_configuration, result_md5hash, tmp_path
    ):
        # NOTE: For now not testing pdf files. Setting the SOURCE_DATE_EPOCH
        # didn't resolve the variability across platforms, getting different
        # md5 hash values. Not sure if it is possible to do regression testing
        # with the pdf files.
        # Set the SOURCE_DATE_EPOCH environment variable value so that the pdf,ps files
        # created have the same date. The file content includes the date time and we want
        # to ignore that difference.
        # https://github.com/matplotlib/matplotlib/issues/6317/
        # os.environ["SOURCE_DATE_EPOCH"] = "42"
        output_dir = tmp_path
        # Run the script, output files are written to the output_path directory
        # these are csv and pdf files
        characterize_data(
            [
                str(self.data_path / "CIRS057A_MR_CT_DICOM"),
                str(output_dir / output_file),
                analysis_type,
                "--configuration_file",
                str(self.data_path / user_configuration),
                "--float_precision",
                "3",
            ]
        )
        # csv files needs to be modified as follows before comparing to expected values:
        # 1. Modify absolute file paths to only include file name so that they are independent
        #    of file location.
        # 2. Sort the file names in the "files" column, os.walk returns directories and file
        #    names in arbitrary order and the order is different across operating systems.
        # 3. Sort the image entries (per series or per file) according to MD5 hash as the row order
        #    depends on the directory order which isn't consistent, same issue as in 2.
        result_files = output_dir.glob("*.csv")
        for file in result_files:
            df = pd.read_csv(file).sort_values(by="MD5 intensity hash")
            df["files"] = df["files"].apply(
                lambda x: sorted([pathlib.Path(fname).name for fname in eval(x)])
            )
            df.to_csv(file, index=False)
        # Below we convert the generators to lists and concatenate them. A nicer way of
        # concatenating iterables with a large number of entries is to use itertools.chain().
        # In our case, the number of entries is small (<5) and we don't want to add the dependency
        # on the itertools package, so just convert to list.
        assert (
            self.files_md5(
                ascii_file_list=list(output_dir.glob("*.csv"))
                + list(output_dir.glob("*.json")),
                binary_file_list=[],  # output_dir.glob("*.pdf"),
            )
            == result_md5hash
        )

    def test_float_precision_mixed_2d_3d(self, tmp_path):
        data_dir = tmp_path / "data"
        data_dir.mkdir()
        img_2d = sitk.Image(10, 12, sitk.sitkUInt8)
        img_2d.SetSpacing([0.123456, 0.654321])
        img_3d = sitk.Image(10, 12, 5, sitk.sitkFloat32)
        img_3d.SetSpacing([0.123456, 0.654321, 1.987654])
        sitk.WriteImage(img_2d, data_dir / "image_2d.mha")
        sitk.WriteImage(img_3d, data_dir / "image_3d.mha")
        output_file = tmp_path / "output" / "report.csv"
        assert (
            characterize_data(
                [
                    str(data_dir),
                    str(output_file),
                    "per_file",
                    "--disable_tqdm",
                    "--float_precision",
                    "3",
                ]
            )
            == 0
        )
        df = pd.read_csv(output_file)
        assert "axis direction " not in df.columns
        spacings = {
            pathlib.Path(eval(row["files"])[0]).name: eval(row["image spacing"])
            for _, row in df.iterrows()
        }
        assert spacings["image_2d.mha"] == (0.123, 0.654)
        assert spacings["image_3d.mha"] == (0.123, 0.654, 1.988)

    @pytest.mark.parametrize("extra_args", [[], ["--float_precision", "3"]])
    def test_saved_settings_reusable_as_configuration(self, extra_args, tmp_path):
        # Regression test: the settings file saved by a run must be usable as the
        # configuration file of a subsequent run, also when optional parameters
        # (e.g. float_precision) were not set.
        data_dir = tmp_path / "data"
        data_dir.mkdir()
        sitk.WriteImage(sitk.Image(10, 12, sitk.sitkUInt8), data_dir / "image.png")
        saved_settings = []
        configuration_args = []
        for run in ["first", "second"]:
            output_dir = tmp_path / run
            assert (
                characterize_data(
                    [
                        str(data_dir),
                        str(output_dir / "report.csv"),
                        "per_file",
                        "--disable_tqdm",
                        "--max_processes",
                        "3",
                    ]
                    + (extra_args if run == "first" else configuration_args)
                )
                == 0
            )
            settings_files = list(output_dir.glob("*characterize_data_settings.json"))
            assert len(settings_files) == 1
            saved_settings.append(settings_files[0])
            configuration_args = ["--configuration_file", str(settings_files[0])]
        assert saved_settings[0].read_text() == saved_settings[1].read_text()

    def test_worker_processes_single_threaded(self):
        # Worker processes do not necessarily inherit the parent's global thread
        # setting (spawn/forkserver start methods), the pool must configure them.
        original_num_threads = sitk.ProcessObject.GetGlobalDefaultNumberOfThreads()
        sitk.ProcessObject.SetGlobalDefaultNumberOfThreads(2)
        try:
            with concurrent.futures.ProcessPoolExecutor(
                1, initializer=_set_single_thread
            ) as executor:
                num_threads = executor.submit(
                    sitk.ProcessObject.GetGlobalDefaultNumberOfThreads
                ).result()
        finally:
            sitk.ProcessObject.SetGlobalDefaultNumberOfThreads(original_num_threads)
        assert num_threads == 1

    def test_thumbnail_mostly_constant_image_retains_intensity_variation(self):
        # More than 75% of the pixels have the same value so Q1 == Q3, the window
        # level interval must not collapse and discard the intensity information.
        arr = np.full((16, 16), 100, dtype=np.uint16)
        arr.ravel()[:25] = 100 + np.arange(25) * 15
        thumbnail = image_to_thumbnail(
            sitk.GetImageFromArray(arr), [16, 16], sitk.sitkNearestNeighbor, 2
        )
        assert len(np.unique(sitk.GetArrayViewFromImage(thumbnail))) == 25

    def test_thumbnail_constant_image(self):
        thumbnail = image_to_thumbnail(
            sitk.Image(10, 10, sitk.sitkUInt16) + 7, [10, 10], sitk.sitkLinear, 2
        )
        assert thumbnail.GetSize() == (10, 10)
        assert len(np.unique(sitk.GetArrayViewFromImage(thumbnail))) == 1

    def test_thumbnail_single_pixel_size(self):
        thumbnail = image_to_thumbnail(
            sitk.Image(20, 10, sitk.sitkUInt8), [1, 1], sitk.sitkNearestNeighbor, 2
        )
        assert thumbnail.GetSize() == (1, 1)

    def test_thumbnail_color_image_to_gray(self):
        # Compare the conversion from RGB to gray (sRGB gamma correction) to a numpy reference.
        rng = np.random.default_rng(0)
        rgb = rng.integers(0, 256, (16, 16, 3), dtype=np.uint8)
        # very dark pixels use the linear part of the gamma correction
        rgb[0, 0] = (0, 0, 0)
        rgb[0, 1] = (1, 0, 0)
        rgb[0, 2] = (0, 1, 0)
        intensity = (
            0.2126 * rgb[..., 0] + 0.7152 * rgb[..., 1] + 0.0722 * rgb[..., 2]
        ) / 255.0
        gamma_corrected = np.where(
            intensity <= 0.0031308,
            12.92 * intensity,
            1.055 * intensity ** (1 / 2.4) - 0.055,
        )
        expected = (
            (gamma_corrected - gamma_corrected.min())
            / (gamma_corrected.max() - gamma_corrected.min())
            * 255
        )
        image = sitk.GetImageFromArray(rgb, isVector=True)
        thumbnail = image_to_thumbnail(image, [16, 16], sitk.sitkNearestNeighbor, 2)
        assert np.abs(sitk.GetArrayViewFromImage(thumbnail) - expected).max() < 1.5

    @pytest.mark.parametrize(
        "num_components, expected_pixel_type",
        [
            (1, "8-bit unsigned integer gray"),
            (2, None),
            (3, "vector of 8-bit unsigned integer 3 channels gray"),
            (4, "vector of 8-bit unsigned integer 4 channels gray"),
            (5, None),
        ],
    )
    def test_number_of_components(self, num_components, expected_pixel_type, tmp_path):
        # Only scalar images and 3 or 4 element vector images (RGB, RGBA) are supported.
        # Other images must be reported as problematic (only the file name, expected
        # pixel type is None) and not partially inspected.
        file_name = str(tmp_path / "image.mha")
        channels = [sitk.Image(10, 12, sitk.sitkUInt8)] * num_components
        sitk.WriteImage(
            channels[0] if num_components == 1 else sitk.Compose(channels), file_name
        )
        file_info = inspect_single_file(
            file_name,
            thumbnail_settings={
                "thumbnail_sizes": [8, 8],
                "projection_axis": 2,
                "interpolator": sitk.sitkNearestNeighbor,
            },
        )
        # images where inspect_single_file should fail and the dictionary only contains the
        # file name
        if expected_pixel_type is None:
            assert file_info == {"files": [file_name]}
        else:
            assert file_info["image size"] == (10, 12)
            assert file_info["pixel type"] == expected_pixel_type
            assert "thumbnail" in file_info
