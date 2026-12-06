static void sampledev_ring_doorbell(struct sampledev *dev) { writel(dev->tail, dev->regs + SAMPLEDEV_DOORBELL); }
