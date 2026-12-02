# Logging setup shared by the web_ui service scripts.
import logging
import os

import web_ui_utilities as wu


def setup(script):
    log_dir = os.path.join(wu.this_service_dir, "log")
    os.makedirs(log_dir, exist_ok=True)
    logging.basicConfig(filename=os.path.join(log_dir, f"{script}.log"),
                        format="%(asctime)s %(name)-8s %(levelname)-8s %(message)s",
                        datefmt="%m/%d/%Y %I:%M:%S %p", level="INFO")
    logging.info(f"-----Start web_ui {script} script.-----")
