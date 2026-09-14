"""A module with complex branching, perfect for testing the smart coverage loop."""

def calculate_discount(price: float, is_member: bool, code: str, points: int) -> float:
    """Calculate the final price after applying various discounts."""
    if price < 0:
        raise ValueError("Price cannot be negative.")
        
    discount = 0.0
    
    if is_member:
        discount += 0.05
        if points > 1000:
            discount += 0.05
            
    if code == "SUMMER24":
        discount += 0.10
    elif code == "WELCOME":
        if not is_member:
            discount += 0.15
        else:
            discount += 0.02
    elif code == "VIP" and points > 5000:
        discount += 0.20
        
    if discount > 0.50:
        discount = 0.50
        
    final = price * (1.0 - discount)
    
    # Bulk tax rule
    if final > 1000:
        final *= 1.08
    elif final > 500:
        final *= 1.05
        
    return round(final, 2)
