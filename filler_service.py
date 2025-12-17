import asyncio
import os
import json
from playwright.async_api import async_playwright
# from playwright_stealth import stealth
import google.generativeai as genai

class DisplayAllocator:
    _assignments = {}
    _pool = list(range(10, 13)) # Displays :10, :11, :12

    @classmethod
    def get_display(cls, user_email):
        # Return assigned or assign new
        if user_email in cls._assignments:
            return cls._assignments[user_email]
        
        # Simple Round Robin / Fill Up logic
        # For true isolation, we shouldn't share.
        # But MVP with 3 slots?
        # Let's simple hash assign for now if pool is full, or error?
        # Better: Assign next available. If full, share (not ideal) or error.
        
        # Map user to unique slot 0, 1, 2
        import hashlib
        slot = int(hashlib.md5(user_email.encode()).hexdigest(), 16) % len(cls._pool)
        display_num = cls._pool[slot]
        
        # ideally we track usage, but for now fixed slot per user is deterministic
        cls._assignments[user_email] = f":{display_num}"
        return f":{display_num}"

class BrowserManager:
    _instances = {}

    def __init__(self, user_email):
        self.user_email = user_email
        self.playwright = None
        self.context = None
        # Unique directory per user
        safe_email = "".join([c if c.isalnum() else "_" for c in user_email])
        self.user_data_dir = os.path.join(os.getcwd(), "chrome_data", safe_email)
        os.makedirs(self.user_data_dir, exist_ok=True)
        # Assign Display
        self.display = DisplayAllocator.get_display(user_email)
        print(f"BrowserManager: User {user_email} assigned to {self.display}")

    @classmethod
    def get_instance(cls, user_email):
        if user_email not in cls._instances:
            cls._instances[user_email] = BrowserManager(user_email)
        return cls._instances[user_email]

    def is_open(self):
        if self.context and self.context.pages:
            for page in self.context.pages:
                if not page.is_closed():
                    return True
        return False

    def cleanup_lock_file(self):
        print(f"Checking for stale locks in: {self.user_data_dir}")
        for lock_name in ["SingletonLock", "SingletonSocket", "SingletonCookie"]:
            lock_file = os.path.join(self.user_data_dir, lock_name)
            if os.path.exists(lock_file) or os.path.islink(lock_file):
                try:
                    os.remove(lock_file)
                    print(f"Removed stale lock file: {lock_file}")
                except Exception as e:
                    print(f"Warning: Could not remove {lock_name}: {e}")
            else:
                print(f"No stale {lock_name} found.")

    async def launch_browser(self):
        if self.is_open():
            return self.context

        if not self.playwright:
            self.playwright = await async_playwright().start()

        # Cleanup SingletonLock if it exists (common in Docker restarts)
        self.cleanup_lock_file()

        args = [
            "--start-maximized",
            "--disable-blink-features=AutomationControlled",
            "--no-sandbox",
            "--disable-infobars",
            "--disable-dev-shm-usage",
            "--disable-gpu"
        ]
        
        user_agent = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36"

        # Explicitly set DISPLAY for this browser instance
        env = os.environ.copy()
        env["DISPLAY"] = self.display

        try:
            # First attempt
            self.context = await self.playwright.chromium.launch_persistent_context(
                self.user_data_dir,
                headless=False,
                args=args,
                user_agent=user_agent,
                env=env # VITAL: Use specific display
            )
        except Exception as e:
            import sys
            import shutil
            sys.stderr.write(f"Error launching browser: {e}. Attempting to clean profile and retry...\n")
            sys.stderr.flush()
            
            # WIPE PROFILE and RETRY
            try:
                if os.path.exists(self.user_data_dir):
                    shutil.rmtree(self.user_data_dir)
                os.makedirs(self.user_data_dir, exist_ok=True)
                
                self.context = await self.playwright.chromium.launch_persistent_context(
                    self.user_data_dir,
                    headless=False,
                    args=args,
                    user_agent=user_agent,
                    env=env
                )
            except Exception as e2:
                sys.stderr.write(f"Critical Error after cleanup: {e2}\n")
                sys.stderr.flush()
                # Last ditch: try channel arg just in case, though likely not needed
                raise e2
        
        if not self.context.pages:
            page = await self.context.new_page()
        else:
            page = self.context.pages[0]
            
        return self.context

    async def close_browser(self):
        if self.context:
            await self.context.close()
            self.context = None
        if self.playwright:
            await self.playwright.stop()
            self.playwright = None


class GFormFiller:
    def __init__(self, api_key, user_email):
        self.api_key = api_key
        if self.api_key:
            genai.configure(api_key=self.api_key)
            self.model_name = 'gemini-2.5-flash-lite'
            self.model = genai.GenerativeModel(self.model_name)
        else:
            self.model = None
        self.answer_cache = {} 
        self.personal_info_keywords = ['name', 'email', 'roll no', 'roll number', 'phone', 'mobile', 'address', 'id', 'department', 'college']
        self.browser_manager = BrowserManager.get_instance(user_email)
        
        # Persistent Cache (User Specific?)
        # For now, let's keep it global or per user. Per user is safer for privacy.
        safe_email = "".join([c if c.isalnum() else "_" for c in user_email])
        self.cache_file = os.path.join(os.getcwd(), "chrome_data", safe_email, "qa_cache.json")
        self.persistent_cache = self.load_cache()

    def load_cache(self):
        if os.path.exists(self.cache_file):
            try:
                with open(self.cache_file, 'r') as f:
                    return json.load(f)
            except Exception as e:
                print(f"Error loading cache: {e}")
                return {}
        return {}

    def save_cache(self):
        try:
            with open(self.cache_file, 'w') as f:
                json.dump(self.persistent_cache, f, indent=2)
        except Exception as e:
            print(f"Error saving cache: {e}")

    async def log(self, message, websocket=None):
        import sys
        sys.stderr.write(f"{message}\n")
        sys.stderr.flush()
        if websocket:
            try:
                await websocket.send_json({"type": "log", "message": message})
            except Exception:
                pass

    async def ask_user_batch(self, questions, websocket):
        if not websocket or not questions:
            return {q: "Dummy Value" for q in questions}
        
        await self.log(f"Waiting for user input for {len(questions)} fields...", websocket)
        await websocket.send_json({
            "type": "request_batch_input",
            "questions": questions
        })
        
        response = await websocket.receive_json()
        return response.get("values", {})

    async def ensure_login(self, page, websocket=None):
        await self.log("Checking login status...", websocket)
        if not self.model:
             await self.log("WARNING: Gemini API Key not set. AI filling will use dummy values.", websocket)

        try:
            await page.goto("https://accounts.google.com/")
            await asyncio.sleep(2)

            if await page.query_selector('a[href*="accounts.google.com/SignOutOptions"]') or \
               "myaccount.google.com" in page.url:
                await self.log("Already logged in.", websocket)
                return

            await self.log("Login required. Please log in via the Remote Browser View.", websocket)
            await self.log("Waiting for login...", websocket)
            
            while True:
                await asyncio.sleep(2)
                if "myaccount.google.com" in page.url:
                    await self.log("Login detected!", websocket)
                    break
                if await page.query_selector('a[href*="accounts.google.com/SignOutOptions"]'):
                        await self.log("Login detected!", websocket)
                        break
                
                if page.is_closed():
                    await self.log("Browser closed during login check.", websocket)
                    raise Exception("Browser closed")

        except Exception as e:
            await self.log(f"Error checking login: {e}", websocket)

    def get_batch_answers(self, batch):
        to_process = []
        cached_answers = {}
        
        for item in batch:
            q_text = item['question']
            if q_text in self.persistent_cache:
                cached_answers[str(item['id'])] = self.persistent_cache[q_text]
            else:
                to_process.append(item)
        
        if not to_process:
            return cached_answers

        if not self.model:
            return cached_answers
            
        prompt = f"""
        You are an expert at answering multiple choice questions.
        Task: Select the single best answer for each question from the options provided.
        
        Input Questions:
        {json.dumps(to_process, indent=2)}
        
        Return a JSON object where keys are the question IDs (as strings) and values are the exact text of the selected option.
        Example format:
        {{
          "0": "Option A",
          "1": "Option B"
        }}
        Return ONLY the raw JSON string. Do not use markdown code blocks.
        """
        
        try:
            response = self.model.generate_content(prompt)
            text = response.text.strip()
            if text.startswith("```json"):
                text = text[7:]
            if text.startswith("```"):
                text = text[3:]
            if text.endswith("```"):
                text = text[:-3]
            
            new_answers = json.loads(text.strip())
            
            for q_item in to_process:
                q_id_str = str(q_item['id'])
                if q_id_str in new_answers:
                    self.persistent_cache[q_item['question']] = new_answers[q_id_str]
            
            self.save_cache()
            cached_answers.update(new_answers)
            return cached_answers
            
        except Exception as e:
            print(f"Error in batch processing: {e}")
            return cached_answers

    def get_text_answer(self, question):
        if question in self.persistent_cache:
            return self.persistent_cache[question]

        if not self.model:
            return "Generated Answer"
        
        prompt = f"""
        You are filling a form. Provide a short, realistic answer for the following question.
        Question: {question}
        
        Answer:
        """
        try:
            response = self.model.generate_content(prompt)
            ans = response.text.strip()
            self.persistent_cache[question] = ans
            self.save_cache()
            return ans
        except Exception:
            return "Generated Answer"

    async def analyze_and_fill(self, url, websocket=None):
        await self.log("Launching browser...", websocket)
        
        try:
            context = await self.browser_manager.launch_browser()
        except Exception as e:
            await self.log(f"Critical Error launching browser: {e}", websocket)
            return

        page = context.pages[0] if context.pages else await context.new_page()
        await page.bring_to_front()
        
        await self.ensure_login(page, websocket)
        
        # No need to minimize in SaaS mode, as user views it via VNC
        
        await self.log(f"Navigating to form: {url}", websocket)
        try:
            await page.goto(url, timeout=60000)
            await page.wait_for_load_state('networkidle')
        except Exception as e:
            await self.log(f"Error loading URL: {e}", websocket)
            return

        await self.log("Analyzing form...", websocket)
        
        while True:
            await asyncio.sleep(1)
            if page.is_closed():
                 await self.log("Browser page closed by user.", websocket)
                 break

            question_blocks = await page.query_selector_all('div[role="listitem"]')
            
            if not question_blocks:
                # Check for common Google Form error states
                body_text = await page.inner_text("body")
                if "You need permission" in body_text:
                     await self.log("Error: You need permission to view this form. Try switching accounts.", websocket)
                     break
                if "File you are looking for does not exist" in body_text or "Page Not Found" in body_text:
                     await self.log("Error: Form URL is invalid or the form is closed.", websocket)
                     break
                
                if await page.query_selector("text=Your response has been recorded") or \
                   await page.query_selector("text=Submit another response"):
                    await self.log("Form submitted successfully!", websocket)
                    break
            
            
            personal_fields_to_ask = []
            personal_field_elements = {} 
            
            for block in question_blocks:
                question_text_el = await block.query_selector('div[role="heading"]')
                if not question_text_el: continue
                
                question_text = await question_text_el.inner_text()
                question_text_clean = question_text.replace("*", "").strip()
                
                if question_text_clean in self.answer_cache:
                    continue
                
                text_input = await block.query_selector('input[type="text"], input[type="email"], input[type="number"], input[type="tel"], textarea')
                if text_input:
                    is_personal = any(k in question_text_clean.lower() for k in self.personal_info_keywords)
                    if is_personal:
                        personal_fields_to_ask.append(question_text_clean)
                        personal_field_elements[question_text_clean] = text_input

            if personal_fields_to_ask:
                user_answers = await self.ask_user_batch(personal_fields_to_ask, websocket)
                for q_text, ans in user_answers.items():
                    if q_text in personal_field_elements:
                        await personal_field_elements[q_text].fill(ans)
                        self.answer_cache[q_text] = ans
                        await self.log(f"Filled personal info: {q_text}", websocket)

            batch_queue = []
            block_map = {}
            
            for i, block in enumerate(question_blocks):
                question_text_el = await block.query_selector('div[role="heading"]')
                if not question_text_el: continue
                
                question_text = await question_text_el.inner_text()
                question_text_clean = question_text.replace("*", "").strip()
                
                if question_text_clean in self.answer_cache:
                    continue

                if "record" in question_text_clean.lower() and "@" in question_text_clean:
                     checkbox = await block.query_selector('div[role="checkbox"]')
                     if checkbox:
                         is_checked = await checkbox.get_attribute('aria-checked')
                         if is_checked != 'true':
                             await checkbox.click()
                             await self.log(f"Auto-ticked email recording: {question_text_clean}", websocket)
                         self.answer_cache[question_text_clean] = "checked"
                         continue

                text_input = await block.query_selector('input[type="text"], input[type="email"], input[type="number"], input[type="tel"], textarea')
                if text_input:
                    gen_val = self.get_text_answer(question_text_clean)
                    await text_input.fill(gen_val)
                    self.answer_cache[question_text_clean] = gen_val
                    await self.log(f"Auto-filled text: {question_text_clean[:20]}... -> {gen_val}", websocket)
                    continue

                option_elements = await block.query_selector_all('div[role="radio"], div[role="checkbox"]')
                if option_elements:
                    options = []
                    for opt in option_elements:
                        text = await opt.get_attribute('data-value')
                        if not text:
                            text = await opt.inner_text()
                        options.append(text)
                    
                    if options:
                        q_id = i
                        batch_queue.append({
                            "id": q_id,
                            "question": question_text_clean,
                            "options": options
                        })
                        block_map[q_id] = {"question_text": question_text_clean}

            if batch_queue:
                await self.log(f"Processing {len(batch_queue)} MCQs...", websocket)
                chunk_size = 5
                for i in range(0, len(batch_queue), chunk_size):
                    chunk = batch_queue[i:i+chunk_size]
                    answers = self.get_batch_answers(chunk)
                    
                    for q_item in chunk:
                        q_id_str = str(q_item['id'])
                        if q_id_str in answers:
                            ans = answers[q_id_str]
                            q_text = block_map[q_item['id']]['question_text']
                            self.answer_cache[q_text] = ans
                            await self.log(f"Answered: {q_text[:30]}... -> {ans}", websocket)

            for block in question_blocks:
                question_text_el = await block.query_selector('div[role="heading"]')
                if not question_text_el: continue
                question_text = (await question_text_el.inner_text()).replace("*", "").strip()
                
                cached_answer = self.answer_cache.get(question_text)
                if not cached_answer or cached_answer == "checked": continue
                
                option_elements = await block.query_selector_all('div[role="radio"], div[role="checkbox"]')
                for opt in option_elements:
                    text = await opt.get_attribute('data-value') or await opt.inner_text()
                    if text == cached_answer:
                        is_checked = await opt.get_attribute('aria-checked')
                        if is_checked != 'true':
                            await opt.click()
                        break

            next_button = await page.query_selector('div[role="button"] span:text-is("Next")')
            if next_button:
                await self.log("Clicking Next...", websocket)
                await next_button.click()
                await page.wait_for_load_state('networkidle')
                await asyncio.sleep(2)
            else:
                submit_button = await page.query_selector('div[role="button"] span:text-is("Submit")')
                if submit_button:
                    await self.log("Reached Submit button.", websocket)
                    await self.log("Form filling complete. Please verify and submit manually.", websocket)
                    await websocket.send_json({"type": "complete", "message": "Form filled! Verify and submit in the Remote Browser View."})
                    
                    while True:
                        if page.is_closed():
                            break
                        await asyncio.sleep(1)
                else:
                    await self.log("End of form (no Submit button found).", websocket)
                break

        await self.log("Browser session ended.", websocket)
