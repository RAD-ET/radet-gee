import base64
import logging
import os

import ee
import google.oauth2.credentials
import pytest


@pytest.fixture(scope="session", autouse=True)
def test_init():
    logging.basicConfig(level=logging.DEBUG, format='%(message)s')
    logging.getLogger('googleapiclient').setLevel(logging.ERROR)
    logging.debug('Test Setup')

    # For GitHub Actions authenticate using workload identify federation
    if "ACTION_EE_TOKEN" in os.environ:
        creds = google.oauth2.credentials.Credentials(os.getenv('ACTION_EE_TOKEN'))
        ee.Initialize(creds, project=os.getenv('PROJECT_ID'))
    else:
        ee.Initialize()
