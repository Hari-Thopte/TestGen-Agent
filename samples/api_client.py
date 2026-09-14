"""A module with HTTP requests and OS imports, perfect for testing mock detection."""

import os
import json
import requests
import urllib.parse

class GithubClient:
    """A simple client for the GitHub API."""
    
    def __init__(self, token: str | None = None) -> None:
        self.token = token or os.getenv("GITHUB_TOKEN")
        self.base_url = "https://api.github.com"
        
    def get_user_profile(self, username: str) -> dict[str, object]:
        """Fetch a GitHub user's profile information."""
        if not username.isalnum():
            raise ValueError("Invalid username format")
            
        headers = {"Accept": "application/vnd.github.v3+json"}
        if self.token:
            headers["Authorization"] = f"token {self.token}"
            
        response = requests.get(f"{self.base_url}/users/{username}", headers=headers, timeout=10)
        
        if response.status_code == 404:
            return {"error": "User not found"}
            
        response.raise_for_status()
        data = response.json()
        
        return {
            "login": data.get("login"),
            "name": data.get("name"),
            "repos": data.get("public_repos", 0),
            "followers": data.get("followers", 0)
        }
