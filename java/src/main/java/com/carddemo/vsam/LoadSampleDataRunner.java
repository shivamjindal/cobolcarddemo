package com.carddemo.vsam;

import java.io.IOException;
import java.nio.file.Path;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.ApplicationArguments;
import org.springframework.boot.ApplicationRunner;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.stereotype.Component;

/** Runs the loader at startup when {@code carddemo.load-sample-data-from} names the legacy {@code app/} directory. */
@Component
@ConditionalOnProperty("carddemo.load-sample-data-from")
class LoadSampleDataRunner implements ApplicationRunner {

    private static final Logger log = LoggerFactory.getLogger(LoadSampleDataRunner.class);

    private final SampleDataLoader loader;
    private final Path appDir;

    LoadSampleDataRunner(SampleDataLoader loader, @Value("${carddemo.load-sample-data-from}") Path appDir) {
        this.loader = loader;
        this.appDir = appDir;
    }

    @Override
    public void run(ApplicationArguments args) throws IOException {
        log.info("Loaded sample data from {}: {}", appDir, loader.loadAll(VsamTables.load(appDir)));
    }
}
