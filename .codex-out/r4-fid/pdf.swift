import Foundation
import PDFKit
let url = URL(fileURLWithPath: CommandLine.arguments[1])
let doc = PDFDocument(url: url)!
for i in 0..<doc.pageCount {
    let page = doc.page(at: i)!
    print("\n=== PDF PAGE \(i+1) ===\n\(page.string ?? "")")
}
