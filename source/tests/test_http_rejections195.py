"""Early HTTP rejections have bounded bodies without reading hostile input."""
import io
import json
from email.message import Message
from unittest.mock import Mock
from braid_client.server import HardenedBraidHTTPHandler


def handler(headers):
    value=HardenedBraidHTTPHandler.__new__(HardenedBraidHTTPHandler)
    value.headers=Message()
    for name,content in headers.items():value.headers[name]=content
    value.rfile=Mock()
    value.wfile=io.BytesIO()
    value._set_security_headers=Mock()
    return value


def assert_bounded(value,status,error):
    raw=value.wfile.getvalue()
    value._set_security_headers.assert_called_once_with('application/json',status,content_length=len(raw))
    assert json.loads(raw)['error']==error
    value.rfile.read.assert_not_called()


def test_cross_origin_post_rejection_is_bounded_before_reading():
    value=handler({'Host':'127.0.0.1:8746','Origin':'https://evil.example','Content-Length':'40','Content-Type':'application/json'})
    value.do_POST()
    assert_bounded(value,403,'ERR_LOCAL_UI_CONTEXT')


def test_non_json_post_rejection_is_bounded_before_reading():
    value=handler({'Host':'127.0.0.1:8746','Content-Length':'2','Content-Type':'text/plain'})
    value.do_POST()
    assert_bounded(value,415,'ERR_JSON_CONTENT_TYPE_REQUIRED')
