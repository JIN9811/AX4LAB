from setuptools import setup, Distribution
class BinaryDistribution(Distribution):
    def has_ext_modules(self):
        return True
setup(name='pyrealsense2', version='2.58.2.0+dds.local',
      description='RealSense SDK 2.58.2 with DDS for this ARM64 Python 3.12 host',
      packages=['pyrealsense2'], package_data={'pyrealsense2':['*.so']},
      distclass=BinaryDistribution, python_requires='>=3.12,<3.13')
