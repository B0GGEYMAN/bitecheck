"""Test around pandas GH 9435 (read_csv not applying dtype to the index_col column).

CAVEAT: this does not fully meet the brief.
embed_and_write_batched() calls read_csv(mapping_file, index_col=0) with no dtype,
so the pipeline.py code as shown never reaches GH 9435. Upgrading pandas alone
should not change the result: this test is expected to FAIL on the unchanged
project with both pandas 1.1.0 and 1.4.0, because pandas infers integer IDs and
h5py needs string dataset names. It should PASS only with a workaround in the
project, for example this line right after the read_csv call:
    mapping_file.index = mapping_file.index.astype(str)

Only pipeline.py was reviewed, and this test has not been run.
"""
import h5py
import numpy as np

from bio_embeddings.embed.pipeline import embed_and_write_batched


class FakeEmbedder:
    """Stands in for a real model, so no weights have to be downloaded."""

    embedding_dimension = 3
    number_of_layers = 1

    def embed_many(self, sequences, batch_size=None):
        for sequence in sequences:
            yield np.ones((len(sequence), self.embedding_dimension), dtype=np.float32)

    def reduce_per_protein(self, embedding):
        return embedding.mean(axis=0)


class TmpFileManager:
    def __init__(self, root):
        self.root = root

    def create_file(self, prefix, stage, file_name, extension=""):
        return str(self.root / (file_name + extension))


def test_numeric_sequence_ids_become_hdf5_dataset_names(tmp_path):
    fasta = tmp_path / "remapped_sequences.fasta"
    fasta.write_text(">0\nSEQW\n>1\nPROTEIN\n")
    mapping = tmp_path / "mapping_file.csv"
    mapping.write_text(",original_id,sequence_length\n0,first,4\n1,second,7\n")

    result = embed_and_write_batched(
        FakeEmbedder(),
        TmpFileManager(tmp_path),
        {
            "prefix": str(tmp_path),
            "stage_name": "embed",
            "remapped_sequences_file": str(fasta),
            "mapping_file": str(mapping),
            "max_amino_acids": 100,
            "reduce": True,
        },
    )

    with h5py.File(result["embeddings_file"], "r") as embeddings:
        assert sorted(embeddings.keys()) == ["0", "1"]
        assert embeddings["0"].shape == (4, 3)
        assert embeddings["1"].shape == (7, 3)

    with h5py.File(result["reduced_embeddings_file"], "r") as reduced:
        assert sorted(reduced.keys()) == ["0", "1"]
