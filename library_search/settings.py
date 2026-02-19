BOT_NAME = "library_search"

SPIDER_MODULES = ["library_search.spiders"]
NEWSPIDER_MODULE = "library_search.spiders"

# Crawl responsibly by identifying yourself
#USER_AGENT = "LibrarySearch (+http://yourdomain.com)"

# Obey robots.txt rules
ROBOTSTXT_OBEY = False

'''
# Add exceptions for specific domains
ROBOTSTXT_RULES = [
    ('blu-ray.com', False),
    ('www.blu-ray.com', False),
]
'''
# Configure maximum concurrent requests
CONCURRENT_REQUESTS = 4

# Configure a delay for requests for the same website (default: 0)
DOWNLOAD_DELAY = 1
# The download delay setting will honor only one of:
CONCURRENT_REQUESTS_PER_DOMAIN = 2
CONCURRENT_REQUESTS_PER_IP = 2

# Disable cookies (enabled by default)
COOKIES_ENABLED = True

# Disable Telnet Console
TELNETCONSOLE_ENABLED = False

# Override the default request headers
DEFAULT_REQUEST_HEADERS = {
   "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
   "Accept-Language": "en",
}

# Enable or disable spider middlewares
SPIDER_MIDDLEWARES = {
   # "library_search.middlewares.LibrarySearchSpiderMiddleware": 543,
}

# Enable or disable downloader middlewares
DOWNLOADER_MIDDLEWARES = {
   "library_search.middlewares.SeleniumMiddleware": 543,
   "library_search.middlewares.LibrarySearchDownloaderMiddleware": 544,
}

# Configure item pipelines
ITEM_PIPELINES = {
   "library_search.pipelines.MoviePipeline": 300,
   "library_search.pipelines.ExcelWriterPipeline": 400,
}

# Output file path
OUTPUT_FILE = "movies_updated.xlsx"

# Retry configuration
RETRY_ENABLED = True
RETRY_TIMES = 3  # Retry up to 3 times
RETRY_HTTP_CODES = [500, 502, 503, 504, 408, 429]

# Enable and configure logging
LOG_LEVEL = "DEBUG"
LOG_FILE = "library_search.log"

# Enable and configure the AutoThrottle extension
AUTOTHROTTLE_ENABLED = True
AUTOTHROTTLE_START_DELAY = 5
AUTOTHROTTLE_MAX_DELAY = 60
AUTOTHROTTLE_TARGET_CONCURRENCY = 1.0
AUTOTHROTTLE_DEBUG = False

# Enable showing the Scrapy stats when shutdown
STATS_DUMP = True