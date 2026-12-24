# SPDX-License-Identifier: GPL-3.0-only
# Additional permission: see license.md (GPLv3 section 7)
# Node program for the Dragino LoRa/GPS HAT. Needs: g++ make liblgpio-dev nlohmann-json3-dev
#   git submodule update --init     once, for RadioLib
#   make                            the node program
#   make fake                       the same with a simulated radio, for test_dragino.py
RADIOLIB = RadioLib/src
CXXFLAGS = -std=c++20 -O2 -Wall -Wextra
RADIOLIB_OBJS = $(addprefix build/, Hal.o Module.o SX127x.o SX1276.o SX1278.o PhysicalLayer.o LoRaWAN.o LoRaWANBands.o \
	LoRaWANPacMan.o LoRaWANPackageTS003.o LoRaWANPackageTS009.o CRC.o Cryptography.o Utils.o)
VPATH = $(addprefix $(RADIOLIB)/, . modules/SX127x protocols/PhysicalLayer protocols/LoRaWAN utils)

things-mapper-dragino: build/node.o build/stack_radiolib.o $(RADIOLIB_OBJS)
	$(CXX) -o $@ $^ -llgpio -lpthread

fake: things-mapper-fake
things-mapper-fake: build/node.o build/stack_fake.o
	$(CXX) -o $@ $^ -lpthread

build/node.o build/stack_radiolib.o build/stack_fake.o: stack.h
build/stack_radiolib.o: CXXFLAGS += -isystem $(RADIOLIB)
build/%.o: %.cpp | build
	$(CXX) $(CXXFLAGS) -c -o $@ $<
$(RADIOLIB_OBJS): CXXFLAGS = -std=c++17 -O2 -w -I$(RADIOLIB)
build:
	mkdir -p build

clean:
	rm -rf build things-mapper-dragino things-mapper-fake
.PHONY: fake clean
