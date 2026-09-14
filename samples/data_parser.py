"""A data parsing module to demonstrate string processing and exceptions."""

class ParseError(ValueError):
    """Custom exception for parsing errors."""
    pass

def parse_log_line(line: str) -> dict[str, str]:
    """Parse a standard server log line into structured data.
    
    Expected format: [LEVEL] YYYY-MM-DD HH:MM:SS - Message
    """
    if not line:
        raise ParseError("Empty log line")
        
    line = line.strip()
    
    if not line.startswith("["):
        raise ParseError("Missing log level bracket")
        
    parts = line.split("]", 1)
    if len(parts) != 2:
        raise ParseError("Malformed log level")
        
    level = parts[0][1:].strip().upper()
    if level not in ("INFO", "WARN", "ERROR", "DEBUG"):
        raise ParseError(f"Unknown log level: {level}")
        
    remainder = parts[1].strip()
    
    if " - " not in remainder:
        raise ParseError("Missing separator ' - '")
        
    timestamp, message = remainder.split(" - ", 1)
    
    return {
        "level": level,
        "timestamp": timestamp.strip(),
        "message": message.strip()
    }
