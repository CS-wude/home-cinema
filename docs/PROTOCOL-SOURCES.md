
- [SABnzbd API reference](https://sabnzbd.org/wiki/advanced/api): addfile/addurl, queue/history and job identifiers; checked 2026-12-03 during adapter implementation.
- [Jellyfin subtitle controller](https://github.com/jellyfin/jellyfin/blob/master/Jellyfin.Api/Controllers/SubtitleController.cs): authenticated subtitle upload uses Base64 Data with format/language; checked 2026-12-03. Real server compatibility still requires acceptance.
- [pywebpush](https://github.com/web-push-libs/pywebpush) 与 PyPI 包约束：pywebpush 2.5.0 要求 cryptography >=47；本候选使用 cryptography 51.0.0 并重新解析哈希锁。实际依赖以 requirements.lock 和 package-lock.json 为准。
