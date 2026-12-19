"""Run the CRM on 127.0.0.1:CRM_PORT (default 8080): python -m crm"""
import logging

import uvicorn
from dotenv import load_dotenv

LOCAL_HOST = "127.0.0.1"

if __name__ == "__main__":
    load_dotenv()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    from crm.app import configured_port

    # Same port the Host check allows.
    uvicorn.run("crm.app:create_app", factory=True, host=LOCAL_HOST, port=configured_port())
