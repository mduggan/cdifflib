from setuptools import setup, Extension

#
# TODO: Delete this file entirely once support for `ext-modules` in
# pyproject.toml is mature.  It just replicates the same information
# otherwise.
#

ext_modules = [Extension("_cdifflib", sources=["_cdifflib.c"]),]

with open("README.md") as f:
    long_description = f.read()

setup(
    name="cdifflib",
    version="2.0.0",
    description="C implementation of parts of difflib",
    long_description=long_description,
    long_description_content_type="text/markdown",
    ext_modules=ext_modules,
    py_modules=["cdifflib"],
    python_requires=">=3.11",
    author="Matthew Duggan",
    author_email="mgithub@guarana.org",
    license="BSD",
    url="https://github.com/mduggan/cdifflib",
    keywords="difflib c diff",
    classifiers=[
        "Development Status :: 5 - Production/Stable",
        "Environment :: Console",
        "Intended Audience :: Developers",
        "License :: OSI Approved :: BSD License",
        "Operating System :: MacOS :: MacOS X",
        "Operating System :: Microsoft :: Windows",
        "Operating System :: POSIX",
        "Programming Language :: Python",
        "Topic :: Software Development",
        "Topic :: Text Processing :: General",
    ],
)
