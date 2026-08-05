from app.config import get_settings

get_settings.cache_clear()
urls = get_settings().rss_urls
print(len(urls))
print(*urls, sep="\n")
