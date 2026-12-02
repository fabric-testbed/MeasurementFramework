# web_ui status (does not change anything).

import logging
import os

import _logsetup
import web_ui_utilities as wu


def main():
    _logsetup.setup("info")
    created = os.path.exists(wu.UNIT_PATH)
    ret_val = {"success": True, "created": created, "active": created and wu.is_active(),
               "path": "/mf/", "socket": wu.SOCKET_PATH}
    if created:
        ret_val["socket_ok"], _ = wu.check_socket()
        ret_val["nginx_proxy"], ret_val["nginx_http_code"] = wu.check_nginx()
    else:
        ret_val["msg"] = "web_ui has not been created yet."
    logging.info(ret_val)
    print(wu.get_json_string(ret_val))


if __name__ == "__main__":
    main()
