import asyncio
import os
import sys

# Add current directory to path so we can import modules
sys.path.append(os.getcwd())

from filler_service import BrowserManager

if sys.platform == 'win32':
    asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())

async def test_browser():
    print("Testing BrowserManager...")
    email = "verification_user@example.com"
    manager = BrowserManager.get_instance(email)
    
    print("Launching browser...")
    try:
        context = await manager.launch_browser()
        print("Browser launched successfully.")
        
        if manager.is_open():
            print("Browser is confirmed open.")
        else:
            print("ERROR: Browser reported as closed immediately.")
            
        print("Closing browser...")
        await manager.close_browser()
        print("Browser closed.")
        print("VERIFICATION SUCCESSFUL")
        
    except Exception as e:
        print(f"VERIFICATION FAILED: {e}")

if __name__ == "__main__":
    if sys.platform == 'win32':
        asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())
    
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    try:
        loop.run_until_complete(test_browser())
    finally:
        loop.close()
