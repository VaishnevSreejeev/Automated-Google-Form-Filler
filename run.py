import uvicorn
import sys
import asyncio

if __name__ == "__main__":
    if sys.platform == 'win32':
        asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())
    
    # Reload is disabled to ensure the event loop policy is correctly applied in the main process
    # If reload is needed, we need a more complex setup or to run this script as the reloader target
    import os
    port = int(os.getenv("PORT", 8001))
    uvicorn.run("app:app", host="0.0.0.0", port=port, reload=False, proxy_headers=True, forwarded_allow_ips='*')
