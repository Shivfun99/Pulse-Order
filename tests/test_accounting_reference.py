"""Independent exact-rational reference, including long/short crossings."""
from fractions import Fraction
import random
import subprocess
import sys

rng=random.Random(19201979)
orders=[(rng.choice('BS'),rng.randrange(1,100),rng.randrange(1,10000)) for _ in range(100000)]
request=''.join(f'{side} {quantity} {price}\n' for side,quantity,price in orders)
process=subprocess.run([sys.argv[1]],input=request,text=True,capture_output=True,check=True)
responses=process.stdout.splitlines()
assert len(responses)==len(orders)
position=cash=cost=realized=0
for (side,quantity,price),response in zip(orders,responses):
    signed=quantity if side=='B' else -quantity
    closed=min(abs(position),quantity) if position*signed<0 else 0
    # Fractions and independent state update deliberately avoid the native
    # quotient/remainder implementation used to bound integer intermediates.
    allocated=int(Fraction(abs(cost)*closed,abs(position))) if closed else 0
    if closed:
        realized+=(price*closed-allocated)*(1 if position>0 else -1)
        if quantity<abs(position):cost-=(1 if position>0 else -1)*allocated
        elif quantity==abs(position):cost=0
        else:cost=(position+signed)*price
    else:cost+=signed*price
    position+=signed;cash-=signed*price
    assert list(map(int,response.split()))==[position,cash,cost,realized]
print('PASS: 100000 independent accounting comparisons')
