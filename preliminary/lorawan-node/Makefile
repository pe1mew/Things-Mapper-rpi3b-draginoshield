# SPDX-License-Identifier: GPL-3.0-only
# Additional permission: see license.md (GPLv3 section 7)
# Makefile for RadioLib LoRaWAN Class A application
# For Raspberry Pi with Dragino LoRa GPS HAT

# Compiler
CXX = g++

# RadioLib path
RADIOLIB_PATH ?= ../RadioLib/src

# Compiler flags
CXXFLAGS = -Wall -Wextra -O2 -g -std=c++17

# Include paths
INCLUDES = -I$(RADIOLIB_PATH)

# Libraries
LIBS = -llgpio -lpthread -lm

# Target
TARGET = radiolib-classA

# Source files
LOCAL_SRCS = main.cpp gps.cpp

# RadioLib sources (core + SX1276 + LoRaWAN)
RADIOLIB_SRCS = \
	$(RADIOLIB_PATH)/Hal.cpp \
	$(RADIOLIB_PATH)/Module.cpp \
	$(RADIOLIB_PATH)/modules/SX127x/SX127x.cpp \
	$(RADIOLIB_PATH)/modules/SX127x/SX1276.cpp \
	$(RADIOLIB_PATH)/modules/SX127x/SX1277.cpp \
	$(RADIOLIB_PATH)/modules/SX127x/SX1278.cpp \
	$(RADIOLIB_PATH)/modules/SX127x/SX1279.cpp \
	$(RADIOLIB_PATH)/protocols/PhysicalLayer/PhysicalLayer.cpp \
	$(RADIOLIB_PATH)/protocols/LoRaWAN/LoRaWAN.cpp \
	$(RADIOLIB_PATH)/protocols/LoRaWAN/LoRaWANBands.cpp \
	$(RADIOLIB_PATH)/utils/CRC.cpp \
	$(RADIOLIB_PATH)/utils/Cryptography.cpp \
	$(RADIOLIB_PATH)/utils/FEC.cpp \
	$(RADIOLIB_PATH)/utils/Utils.cpp

# All sources
SRCS = $(LOCAL_SRCS) $(RADIOLIB_SRCS)

# Object files
OBJS = $(SRCS:.cpp=.o)

# Default target
all: $(TARGET)

$(TARGET): $(OBJS)
	$(CXX) $(CXXFLAGS) -o $@ $^ $(LIBS)
	@echo "Built $(TARGET)"

main.o gps.o: gps.h
main.o: credentials.h

credentials.h:
	@echo "Copy credentials.example.h to credentials.h and fill in your keys"; exit 1

# Compile C++ files
%.o: %.cpp
	$(CXX) $(CXXFLAGS) $(INCLUDES) -c -o $@ $<

# Clean
clean:
	rm -f $(TARGET) $(OBJS)
	rm -f *.o

# Clean all including session
cleanall: clean
	rm -f session.bin

# Run
run: $(TARGET)
	./$(TARGET)

# Info
info:
	@echo "RadioLib Class A Application for Raspberry Pi"
	@echo ""
	@echo "Target: $(TARGET)"
	@echo ""
	@echo "Pin mapping (Dragino LoRa GPS HAT):"
	@echo "  NSS:   GPIO 25"
	@echo "  DIO0:  GPIO 4"
	@echo "  RESET: GPIO 17"
	@echo "  DIO1:  GPIO 23"
	@echo "  SPI:   /dev/spidev0.0"

.PHONY: all clean cleanall run info
