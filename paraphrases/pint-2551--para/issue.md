# Creating a subclass of quantity breaks __setitem__ without providing a helpful error message

**The issue**

Steps to reproduce the bug (using pint 0.9):

```python
import pint
UREG = pint.UnitRegistry()
Q_ = UREG.Quantity

class QClone(Q_):
    pass

arr = QClone([1.0, 2.0], 'm')
arr[0] = Q_(0.0, 'm')
```
triggers the following error:
```
Traceback (most recent call last):
  File "<the test file>", line 9, in <module>
    arr[0] = Q_(0.0, 'm')
  File "...\anaconda2\lib\site-packages\pint\quantity.py", line 1425, in __setitem__
    '`obj.magnitude[%s] = %s`' % (key, value))
pint.errors.DimensionalityError: Cannot convert from '0.0 meter' to 'meter'. Assign a quantity with the same dimensionality or access the magnitude directly as `obj.magnitude[0] = 0.0 meter`
```

This error output offers very little guidance. Checking both objects shows that they use the exact same unit registry, meaning the issue is unrelated to [unit systems](https://pint.readthedocs.io/en/0.9/systems.html).

**What is going on**
Using a subclass forces the [`__setitem__` method](https://github.com/hgrecco/pint/blob/master/pint/quantity.py#L1471) down a specific execution path. Here is the relevant code snippet for context:


```python
# self is the array we set an item of, value is what we put in
if isinstance(value, self.__class__):  
    factor = self.__class__(value.magnitude, value._units / self._units).to_root_units()
else:
    factor = self.__class__(value, self._units ** (-1)).to_root_units()

if isinstance(factor, self.__class__):  # not sure that test is ever False BTW
    if not factor.dimensionless:
        raise DimensionalityError(value, self.units,
                extra_msg='. Assign a quantity with the same dimensionality or '
                        'access the magnitude directly as '
                         '`obj.magnitude[%s] = %s`' % (key, value))
```

Since the value being assigned belongs to the base class rather than the array's derived class, `isinstance(value, self.__class__) == False` evaluates as true. Consequently, `factor` turns into a dimensional quantity and fails the next check. This produces an absurd error message ("cannot convert some_unit to some_unit" is not useful at all when troubleshooting).

**Possible solutions**

Option 1 : Do nothing. (Users who choose to subclass pint classes bear the responsibility of ensuring compatibility, overriding methods as needed, etc.)

Option 2 : Assuming the purpose of the check is simply to determine if `value` is a dimensional quantity, inspect the appropriate attributes directly ([EAFP](https://docs.python.org/3/glossary.html#term-eafp)) by substituting the beginning of the snippet with:

```python
try:
    mag, un = value.magnitude, value._units / self._units
except AttributeError:
    mag, un = value, self._units ** (-1)
factor = self.__class__(mag, un).to_root_units()
```

Because I am not familiar enough with the overall architecture of pint, I wanted to ask before submitting a pull request implementing option 2. It is also possible that there is an alternative solution I have overlooked.
