# middlewares.py

import time
import logging # Use standard Python logging
from scrapy import signals
from scrapy.http import HtmlResponse
from selenium import webdriver
from selenium.webdriver.firefox.service import Service
from selenium.webdriver.firefox.options import Options
from webdriver_manager.firefox import GeckoDriverManager
# Imports for WebDriverWait
from selenium.webdriver.support.ui import WebDriverWait
from selenium.webdriver.support import expected_conditions as EC
from selenium.webdriver.common.by import By
from selenium.common.exceptions import TimeoutException # Import TimeoutException

# Configure logging level for this module if needed, or rely on global config
# logging.basicConfig(level=logging.DEBUG)


class SeleniumMiddleware:
    """
    Scrapy downloader middleware handling JavaScript-rendered pages
    using Selenium with WebDriverWait.
    """

    @classmethod
    def from_crawler(cls, crawler):
        middleware = cls()
        crawler.signals.connect(middleware.spider_opened, signal=signals.spider_opened)
        crawler.signals.connect(middleware.spider_closed, signal=signals.spider_closed)
        # Optionally pass settings or crawler object if needed
        # middleware.some_setting = crawler.settings.get('SOME_SETTING')
        return middleware

    def spider_opened(self, spider):
        """Initialize WebDriver when spider opens."""
        self.setup_driver()
        # Get the spider's logger if you prefer its formatting/level
        # self.logger = spider.logger
        # self.logger.info("SeleniumMiddleware opened, WebDriver started.")
        # Using standard logging:
        logging.info("SeleniumMiddleware opened, WebDriver started.")


    def spider_closed(self, spider):
        """Quit WebDriver when spider closes."""
        if hasattr(self, 'driver') and self.driver:
            logging.info("Closing Selenium WebDriver...") # Use standard logging
            self.driver.quit()
            logging.info("Selenium WebDriver closed.") # Use standard logging

    def setup_driver(self):
        """Configure and initialize the Selenium WebDriver."""
        logging.info("Setting up Selenium WebDriver (Firefox)...") # Use standard logging
        options = Options()
        # Set headless=False if you want to see the browser window
        # options.headless = True # Run without visible window
        options.headless = False # Run with visible window for debugging

        # Performance options (Optional)
        options.set_preference("browser.cache.disk.enable", False)
        options.set_preference("browser.cache.memory.enable", False)
        options.set_preference("browser.cache.offline.enable", False)
        options.set_preference("network.http.use-cache", False)

        try:
            # Use GeckoDriverManager to handle driver download/path
            # Ensure webdriver-manager package is installed: pip install webdriver-manager
            service = Service(GeckoDriverManager().install())
            self.driver = webdriver.Firefox(service=service, options=options)
            # Set page load timeout (Selenium waits for document.readyState == 'complete')
            self.driver.set_page_load_timeout(90) # Wait up to 90 seconds for default page load
            logging.info("Selenium WebDriver setup complete.") # Use standard logging
        except Exception as e:
            logging.error(f"Error setting up Selenium WebDriver: {e}", exc_info=True)
            self.driver = None # Ensure driver is None if setup fails

    # --- Method definition unindented ---
    def process_request(self, request, spider):
        """Process request using Selenium if needed, determined by URL or meta key."""

        # Ensure driver was initialized successfully
        if not hasattr(self, 'driver') or self.driver is None:
            logging.error("Selenium driver not initialized in middleware. Request will not be processed by Selenium.")
            return None # Let Scrapy handle it normally (will likely fail if JS needed)

        # Determine if Selenium should be used for this request
        use_selenium_flag = request.meta.get('use_selenium', False)
        # Apply Selenium if meta flag is true OR if it's a blu-ray.com URL (adjust as needed)
        process_with_selenium = use_selenium_flag or ('blu-ray.com' in request.url)

        if process_with_selenium:
            logging.info(f"Processing with Selenium: {request.url}") # Use standard logging
            try:
                self.driver.get(request.url)

                # --- Use WebDriverWait ---
                wait_time = 10 # Max seconds to wait for element
                try:
                    # Define the condition to wait for. Examples:
                    # 1. Wait for a specific element unique to loaded results (e.g., results container ID)
                    #    wait_selector = (By.ID, "results_container_id") # Replace with actual ID/selector
                    # 2. Wait for any element matching a partial selector relevant to results
                    #    wait_selector = (By.CSS_SELECTOR, "div.search-result") # Replace with actual selector
                    # 3. Wait for the specific element needed later (used for Blu-ray)
                    #    This might be the most reliable if the element appears late.
                    if 'blu-ray.com' in request.url:
                         # Wait for either the main link attribute or the canonical link tag
                         wait_selector = (By.CSS_SELECTOR, "a[data-globalproductid], link[rel='canonical']")
                    else:
                         # Define a default wait condition for other selenium requests if needed
                         # For example, wait for the body tag to be present
                         wait_selector = (By.TAG_NAME, "body")

                    logging.debug(f"Selenium waiting up to {wait_time}s for element: {wait_selector}")
                    WebDriverWait(self.driver, wait_time).until(
                        EC.presence_of_element_located(wait_selector)
                        # Use EC.visibility_of_element_located if element needs to be visible
                    )
                    logging.debug(f"Selenium wait finished: Element located.") # Use standard logging
                    # Optional small sleep sometimes helps ensure rendering finishes *after* condition met
                    # time.sleep(0.5)

                except TimeoutException:
                    logging.warning(f"Selenium Timeout: Waited {wait_time}s but expected element {wait_selector} did not appear for {request.url}")
                    # Return an empty response so Scrapy sees it as handled but empty
                    return HtmlResponse(url=request.url, status=204, request=request) # 204 No Content

                # Get page source AFTER waiting
                body = self.driver.page_source
                current_url = self.driver.current_url # Get URL after potential JS redirects
                logging.debug(f"Selenium got page source, length: {len(body)} from URL: {current_url}")

                # Clear cache (Optional but can help prevent memory issues on long runs)
                try:
                    self.driver.execute_script("window.localStorage.clear();")
                    self.driver.execute_script("window.sessionStorage.clear();")
                except Exception as cache_err:
                    logging.warning(f"Could not clear browser cache/storage: {cache_err}")

                # Return the response with rendered content and correct URL
                return HtmlResponse(
                    url=current_url, # Use URL from Selenium driver
                    body=body,
                    encoding='utf-8',
                    request=request # Pass original request back
                )

            except Exception as e:
                logging.error(f"Selenium error processing {request.url}: {e}", exc_info=True) # Use standard logging
                # Let Scrapy handle the failure (e.g., retry middleware) by returning None
                return None

        else: # If Selenium is not needed for this request
            return None # Must return None to allow other middleware/downloader


class LibrarySearchDownloaderMiddleware:
    """
    Placeholder for standard downloader middleware if needed later.
    (Keep as is if you don't have custom logic here)
    """

    @classmethod
    def from_crawler(cls, crawler):
        return cls()

    def process_request(self, request, spider):
        return None

    def process_response(self, request, response, spider):
        return response

    def process_exception(self, request, exception, spider):
        return None