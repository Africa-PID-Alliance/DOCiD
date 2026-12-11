"""
Links stored for RAiDs on publication projects.

Every path that saves a project (create, edit, version) uses build_raid_link, so
a project's `identifier` is always the resolvable link, never the bare ID.
"""
from config import Config


def build_raid_link(raid_id):
    """
    Return the link stored for a RAiD: full URLs are kept as entered, bare
    `prefix/suffix` IDs are appended to RAID_LINK_BASE_URL.
    """
    raid_id = raid_id.strip()
    if raid_id.startswith('http://') or raid_id.startswith('https://'):
        return raid_id
    base_url = Config.RAID_LINK_BASE_URL.rstrip('/')
    return f"{base_url}/{raid_id}"
