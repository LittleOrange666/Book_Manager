"""Pure helpers for .torrent files (no I/O)."""
import hashlib

import bencodepy


def calculate_torrent_hash(torrent_bytes: bytes) -> str:
    """Uppercase SHA-1 info-hash. Raises ValueError for anything that is not a valid torrent."""
    try:
        torrent_data = bencodepy.decode(torrent_bytes)
        info_data = bencodepy.encode(torrent_data[b'info'])
        return hashlib.sha1(info_data).hexdigest().upper()
    except Exception as e:
        raise ValueError(f"Failed to calculate torrent hash: {e}")


def extract_torrent_title(torrent_bytes: bytes) -> str:
    try:
        torrent_data = bencodepy.decode(torrent_bytes)
        title = torrent_data.get(b'info', {}).get(b'name')
        if not title:
            raise ValueError("Torrent file does not contain a 'name' field.")
        return title.decode('utf-8')
    except Exception as e:
        raise ValueError(f"Error extracting title: {e}")
