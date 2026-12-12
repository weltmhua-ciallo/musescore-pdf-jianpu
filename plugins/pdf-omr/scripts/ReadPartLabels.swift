import Foundation
import Vision

struct Reading: Encodable {
    let file: String
    let text: String
    let confidence: Float
}

var readings: [Reading] = []
for path in CommandLine.arguments.dropFirst() {
    let url = URL(fileURLWithPath: path)
    let request = VNRecognizeTextRequest()
    request.recognitionLevel = .accurate
    request.recognitionLanguages = ["en-US", "zh-Hans"]
    request.usesLanguageCorrection = false
    do {
        try VNImageRequestHandler(url: url, options: [:]).perform([request])
        let candidates = (request.results ?? []).compactMap { $0.topCandidates(1).first }
        if candidates.count == 1, let candidate = candidates.first {
            readings.append(Reading(file: url.lastPathComponent, text: candidate.string,
                                    confidence: candidate.confidence))
        }
    } catch {
        continue
    }
}
FileHandle.standardOutput.write(try JSONEncoder().encode(readings))
